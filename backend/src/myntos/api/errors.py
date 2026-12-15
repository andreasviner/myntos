"""Mapping raised errors to HTTP responses.

The domain raises meaning ("this invitation is expired", "that year is
closed"); the status code is a transport detail decided here. One handler and
one table beats a try/except ladder in every endpoint, and it makes the whole
policy readable at once, including the deliberate choices, like every
credential failure being 401 with the same body so the response cannot be used
to enumerate accounts, and every "not yours" being 404 so ids cannot be probed.

Integration failures ride along in the same table. They are not domain errors
(an unreachable external register says nothing about our books), but they reach a
client the same way, and splitting them into a second mechanism would only mean
two places to look up how an error is rendered.

Response shape is ``{"detail": ..., "code": ...}``: ``detail`` is Norwegian
prose the frontend can show, ``code`` is the stable machine-readable name a
client should branch on.
"""

import logging
import re

from fastapi import Request, Response, status
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.aarsregnskap.errors import (
    AarsregnskapChangedError,
    AarsregnskapConfirmationRequiredError,
    AarsregnskapDocumentNotFoundError,
    AarsregnskapFilingNotFoundError,
    AarsregnskapNotReadyError,
    AarsregnskapNotSubmittableError,
    AarsregnskapRemoteError,
    AarsregnskapSubmissionNotAvailableError,
    InvalidAarsregnskapDataError,
)
from myntos.aksjonaer.errors import (
    AksjonaerConfirmationRequiredError,
    AksjonaerDocumentNotFoundError,
    AksjonaerFilingNotFoundError,
    AksjonaerNotReadyError,
    AksjonaerPrefillNotFoundError,
    AksjonaerRemoteError,
    AksjonaerSubmissionNotAvailableError,
    DuplicateShareClassError,
    InvalidAksjonaerDataError,
    ShareClassInUseError,
    ShareClassNotFoundError,
    ShareEventNotFoundError,
    ShareholderInUseError,
    ShareholderNotFoundError,
)
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotAvailableError,
    AmeldingNotFiledElsewhereError,
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.auth.agent_keys import is_agent_credential
from myntos.auth.approvals import REPLAY_SCOPE, ApprovalHeld
from myntos.auth.idempotency import IDEMPOTENCY_REPLAYED_HEADER, IdempotencyReplayedError
from myntos.auth.integration_keys import is_integration_key
from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    InvalidSandboxRequestError,
    OAuthClientNotFoundError,
    OAuthMcpError,
    SandboxLimitError,
    SandboxNotFoundError,
)
from myntos.auth.operator import NotTheOperatorError, OperatorError, OperatorPageOffError
from myntos.auth.passkeys import (
    DuplicatePasskeyError,
    InvalidPasskeyPayloadError,
    PasskeyChallengeError,
    PasskeyError,
    PasskeyLimitError,
    PasskeyNotFoundError,
    PasskeyVerificationError,
)
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.error_messages_en import translate_error_detail, translate_http_detail
from myntos.core.i18n import current_language
from myntos.domain.altinn.errors import (
    ClientDelegationsScopeMissingError,
    DialogNotFoundError,
    DialogportenRemoteError,
    InvalidDialogQueryError,
    InvalidSystemUserResourceError,
    SystemUserNotApprovedError,
    SystemUserNotAvailableError,
    SystemUserOrgnrMismatchError,
    SystemUserRateLimitedError,
    SystemUserRemoteError,
    SystemUserRequestNotFoundError,
)
from myntos.domain.anlegg.errors import (
    AccountingEventNotFoundError,
    DepreciationExistsError,
    DepreciationNotPostableError,
    FixedAssetNotFoundError,
    InvalidFixedAssetError,
    InvalidOpeningSaldoError,
    LaterYearDepreciatedError,
    NoDepreciationError,
    RegisterYearClosedError,
)
from myntos.domain.arsoppgjor.errors import (
    FarmListConflictError,
    FarmListInvalidError,
    FinancialYearNotFoundError,
    InvalidFarmTaxCardError,
    InvalidOpeningBalanceError,
    InvalidSaldobalanseError,
    InvalidWindingUpDateError,
    NoOpeningBalanceError,
    OpeningBalanceExistsError,
    OpeningBalanceNotAllowedError,
    ReopeningReasonRequiredError,
    WindingUpConflictError,
    YearNotClosableError,
    YearNotReopenableError,
)
from myntos.domain.attestering.errors import (
    AlreadyApprovedByUserError,
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalRequestNotFoundError,
    ApprovalRequiredBeforePaymentError,
    ApprovalRuleNotFoundError,
    InvalidApprovalError,
)
from myntos.domain.avstemming.errors import (
    InvalidReconciliationPeriodError,
    InvalidTaxBookingError,
)
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    BankMatchMismatchError,
    BankRuleNotFoundError,
    BankRuleNotMatchedError,
    BankStatementConflictError,
    BankStatementNotFoundError,
    InvalidBankRuleError,
    InvalidBankStatementError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingFeeAgreementRequiredError,
    OpenBankingNotConfiguredError,
    OpenBankingNotFoundError,
    OpenBankingOcrNotSupportedError,
    OpenBankingOnboardingRequiredError,
    OpenBankingPlanRequiredError,
    OpenBankingRateLimitedError,
    OpenBankingRemoteError,
    UnbalancedBankStatementError,
    UnknownStatementAccountError,
    UnsupportedStatementCurrencyError,
    VoucherAlreadyMatchedError,
)
from myntos.domain.bilag.errors import (
    AttachmentNotFoundError,
    DocumentTooLargeError,
    ReadingNotFoundError,
    UnsupportedDocumentError,
)
from myntos.domain.budsjett.errors import (
    BudgetNotFoundError,
    InvalidBudgetError,
    NoPriorYearDataError,
)
from myntos.domain.byraa.errors import (
    AmlCheckNotFoundError,
    ByraaError,
    ChecklistItemNotFoundError,
    ChecklistNotFoundError,
    EngagementLetterNotFoundError,
    InvalidByraaDataError,
    VoucherCommentNotFoundError,
)
from myntos.domain.dokumentarkiv.errors import (
    ArchiveDocumentNotFoundError,
    InvalidArchiveDocumentError,
)
from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    CreditExceedsInvoiceError,
    EhfNotAvailableError,
    ExchangeRateUnavailableError,
    FakturaError,
    InvalidDiscountError,
    InvalidExchangeRateError,
    InvalidInvoiceDateError,
    InvalidLanguageError,
    InvalidLineError,
    InvalidLogoError,
    InvalidNumberSeriesError,
    InvalidPdfStyleError,
    InvalidRecurringInvoiceError,
    InvalidReminderError,
    InvalidWriteOffError,
    InvoiceDateChangeNotAllowedError,
    InvoiceNotCompliantError,
    InvoiceNotDraftError,
    InvoiceNotFoundError,
    InvoiceNotWritableOffError,
    LogoNotFoundError,
    NotACustomerError,
    NotCreditableError,
    NotPayableError,
    NotRefundableError,
    NumberSeriesConflictError,
    PaymentExceedsOutstandingError,
    PaymentInFutureError,
    PaymentNotFoundError,
    RecurringInvoiceNotFoundError,
    RefundExceedsCreditNoteError,
    ReminderNotAllowedError,
    ReminderNotFoundError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.vat import UnsupportedSalesTaxCodeError
from myntos.domain.feedback.errors import (
    FeedbackBusyError,
    FeedbackError,
    FeedbackInboxFullError,
    FeedbackNotFoundError,
    InvalidFeedbackError,
)
from myntos.domain.fravaer.errors import (
    AbsenceNotFoundError,
    AbsenceOverlapError,
    AbsenceStateError,
    InntektsmeldingNotFoundError,
    InvalidAbsenceDataError,
    NavForespoerselNotFoundError,
    NavInntektsmeldingNotAvailableError,
    NavInntektsmeldingRemoteError,
    NavInntektsmeldingStateError,
    NavSykmeldingNotFoundError,
)
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    AccountMailRateLimitedError,
    AgentAccessDisabledError,
    AgentKeyNotFoundError,
    AgentKeyRequiredError,
    AgentRateLimitedError,
    AlreadyFiledError,
    ApprovalChangedError,
    ApprovalNotFoundError,
    ApprovalNotPendingError,
    ApprovalTooLargeError,
    AttachmentsNotAcceptedError,
    AuthRateLimitedError,
    BankidAccountError,
    BiometricDeviceLimitError,
    BiometricDeviceNotFoundError,
    CompanyClosureBlockedError,
    CompanyNameMismatchError,
    EmailAlreadyRegisteredError,
    EmailAlreadyVerifiedError,
    EmailDeliveryUnavailableError,
    EmailVerificationRequiredError,
    ErasureBlockedError,
    FilingIsDoneOnThePageError,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    IdempotencyNotSupportedError,
    IdentityAlreadyLinkedError,
    IdentityError,
    IdentityNotFoundError,
    IdPortenLoginRequiredError,
    IntegrationKeyWrongAddressError,
    InvalidAgentScopeError,
    InvalidAgentTokenError,
    InvalidBiometricChallengeError,
    InvalidBiometricDeviceError,
    InvalidBiometricKeyError,
    InvalidBiometricSignatureError,
    InvalidCredentialsError,
    InvalidEmailError,
    InvalidEmailTokenError,
    InvalidFullNameError,
    InvalidGrantError,
    InvalidIdempotencyKeyError,
    InvalidIntegrationAddressError,
    InvalidIntegrationKeyError,
    InvalidInvitationError,
    InvalidProviderSignupError,
    InvalidTotpChallengeError,
    InvalidTotpCodeError,
    InvitationEmailMismatchError,
    InvitationNotFoundError,
    InvitationRateLimitedError,
    LastOwnerError,
    LastSignInMethodError,
    MissingScopeError,
    NoLinkedAccountError,
    NoPasswordSetError,
    NotAMemberError,
    NotAnAccessTokenError,
    NotForAgentKeysError,
    NotForIntegrationKeysError,
    NotYourAgentError,
    PermissionDeniedError,
    ReauthenticationFailedError,
    ReauthenticationRequiredError,
    ReleasedEmailMissingError,
    ReopenBlockedError,
    SessionNotFoundError,
    TooManyPendingApprovalsError,
    TotpAlreadyEnabledError,
    TotpConfirmationFailedError,
    TotpNotAvailableError,
    TotpNotEnabledError,
    TotpNotPendingError,
    TurnstileVerificationError,
    TwoFactorRequiredError,
    UnverifiedProviderEmailError,
    WeakPasswordError,
)
from myntos.domain.laan.errors import (
    DividendNotFoundError,
    DividendPayoutNotFoundError,
    DividendStateError,
    InvalidLoanDataError,
    LoanEventNotFoundError,
    LoanNotFoundError,
    LoanStateError,
)
from myntos.domain.ledger.dimensions import (
    DimensionInUseError,
    DimensionNotFoundError,
    DuplicateDimensionError,
    InactiveDimensionError,
    InvalidDimensionError,
)
from myntos.domain.ledger.errors import (
    AccountInUseError,
    AccountNotFoundError,
    AlreadyReversedError,
    BankAccountNotFoundError,
    CannotReverseHereError,
    ChartIncompleteError,
    ClosedFinancialYearError,
    CompanyAlreadyClaimedError,
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    CompanyOrgnrRequiredError,
    DuplicateAccountError,
    DuplicateBankAccountError,
    DuplicateCompanyError,
    DuplicatePartyError,
    FirstFinancialYearChangeBlockedError,
    FirstFinancialYearClosedYearError,
    FirstFinancialYearEntriesExistError,
    FirstFinancialYearOpeningExistsError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidAmountError,
    InvalidBankAccountError,
    InvalidCashFlowImportError,
    InvalidCompositeEntryError,
    InvalidCountryCodeError,
    InvalidFirstFinancialYearError,
    InvalidGroupingError,
    InvalidOrgnrError,
    InvalidPeriodMonthError,
    InvalidReportPeriodError,
    InvalidVatPeriodError,
    LedgerError,
    NotAuthorizedForPartyError,
    PartyNotFoundError,
    PeriodLockConflictError,
    PeriodLockedError,
    PeriodOutsideBooksError,
    PrimaryBankAccountRequiredError,
    PrivateAddressRequiredError,
    SegmentNotEnabledError,
    TaxCodeNotAllowedError,
    UnknownCashFlowTypeError,
    UnknownTaxCodeError,
    UnlockReasonRequiredError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.posting import TaxRateNotFoundError
from myntos.domain.leverandor.errors import (
    InvalidSupplierInvoiceError,
    InvalidSupplierPrepaymentError,
    LeverandorError,
    NotASupplierError,
    PrepaymentAlreadyReversedError,
    PrepaymentApplicationAlreadyReversedError,
    PrepaymentExceedsRemainingError,
    PrepaymentHasApplicationsError,
    PrepaymentSupplierMismatchError,
    SupplierInvoiceAlreadyReversedError,
    SupplierInvoiceHasPaymentsError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
    SupplierPrepaymentApplicationNotFoundError,
    SupplierPrepaymentNotFoundError,
)
from myntos.domain.lonn.errors import (
    DuplicateEmployeeError,
    EmployeeNotFoundError,
    EmploymentNotFoundError,
    InvalidPayrollDataError,
    NavRefundNotFoundError,
    NavRefundStateError,
    PayrollPiiNotAvailableError,
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
    PayslipNotFoundError,
    SkattekortNotAvailableError,
    SkattekortRemoteError,
)
from myntos.domain.manuelt_bilag.errors import InvalidManualVoucherError
from myntos.domain.mottak.errors import (
    InboundEmailRateLimitedError,
    InboxNotAvailableError,
    InvalidAllowedSenderError,
    InvalidInboundEmailError,
    InvalidWebhookSignatureError,
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
    MottakError,
)
from myntos.domain.mva.errors import (
    AdjustmentNotFoundError,
    ConfirmationRequiredError,
    FilingNotFoundError,
    FilingNotSubmittableError,
    InvalidAdjustmentError,
    InvalidPeriodError,
    MeldingChangedError,
    MeldingNotBuildableError,
    NothingNewToFileError,
    NotVatRegisteredError,
    PeriodNotOverError,
    SubmissionFailedError,
    UnsupportedCategoryError,
)
from myntos.domain.notifications.errors import (
    InvalidPushDeviceError,
    NotificationError,
    PushCompanyNotFoundError,
)
from myntos.domain.oppgjor.errors import (
    InvalidOppgjorError,
    OppgjorError,
    UnbalancedZReportError,
    UnsupportedSettlementFormatError,
)
from myntos.domain.peppol.errors import (
    AccessPointRefusedError,
    AccessPointUnavailableError,
    AlreadySentError,
    CompanyAddressMissingError,
    CompanyNotConfirmedError,
    EhfMonthlyLimitError,
    IncomingInvoiceAlreadyBookedError,
    IncomingInvoiceDismissedError,
    IncomingInvoiceInvalidError,
    IncomingInvoiceNotFoundError,
    NotRegisteredError,
    NotSendableError,
    PeppolError,
    PeppolNotAvailableError,
    ReceivingAlreadyClaimedError,
    ReceivingConflictError,
    RecipientNotOnPeppolError,
    SendUncertainError,
    TransmissionNotFoundError,
)
from myntos.domain.periodisering.errors import (
    AccrualNotCancellableError,
    AccrualNothingToPostError,
    AccrualNothingToReverseError,
    AccrualScheduleNotFoundError,
    InvalidAccrualError,
)
from myntos.domain.produkter.errors import (
    DuplicateProductError,
    InvalidProductError,
    ProductNotFoundError,
    ProduktError,
)
from myntos.domain.reise.errors import (
    ClaimNotApprovableError,
    ClaimNotBookableError,
    ClaimNotDeletableError,
    ClaimNotEditableError,
    ClaimNotPayableError,
    ClaimNotReversibleError,
    EnkDiettNotAllowedError,
    EnkKmCapExceededError,
    InvalidTravelClaimError,
    TravelClaimNotFoundError,
    UnsupportedRateYearError,
)
from myntos.domain.server_errors.errors import ServerErrorLogError, ServerErrorNotFoundError
from myntos.domain.server_errors.recorder import ROUTE_ATTRIBUTE, bind_request_scope
from myntos.domain.skatt.krav import InvalidKravPeriodError
from myntos.domain.skatt_ekstra.errors import CustomsAltinnRemoteError
from myntos.domain.status.errors import (
    InvalidStatusIncidentError,
    StatusError,
    StatusIncidentNotFoundError,
)
from myntos.domain.tilbud.errors import (
    InvalidQuoteError,
    InvalidQuoteTransitionError,
    QuoteAlreadyInvoicedError,
    QuoteNotDeletableError,
    QuoteNotEditableError,
    QuoteNotFoundError,
    TilbudError,
)
from myntos.domain.timer.errors import (
    DuplicateProjectCodeError,
    EntryAlreadyInvoicedError,
    ExpenseAlreadyInvoicedError,
    InvalidTimerDataError,
    NothingToInvoiceError,
    ProjectCustomerRequiredError,
    ProjectInactiveError,
    ProjectInUseError,
    ProjectNotFoundError,
    RebillExpenseNotFoundError,
    TimeEntryNotFoundError,
    TimerError,
)
from myntos.domain.verdipapirer.errors import (
    FormueValuationNotFoundError,
    InvalidFormueValuationError,
    InvalidOwnedSecurityError,
    OwnedSecurityNotFoundError,
)
from myntos.domain.webhooks.errors import (
    InvalidWebhookDataError,
    InvalidWebhookEventsError,
    InvalidWebhookUrlError,
    WebhookError,
    WebhookNotAvailableError,
    WebhookNotFoundError,
)
from myntos.integrations.brreg import (
    BrregError,
    RegisterUnavailableError,
    UnitDeletedError,
    UnitNotFoundError,
)
from myntos.saft.errors import (
    SaftImportError,
    SaftYearNotFoundError,
    UnsupportedSaftVersionError,
)
from myntos.saft.jobs import (
    ImportBusyError,
    ImportedDocumentNotFoundError,
    ImportNotFoundError,
    ImportNotPostableError,
)
from myntos.skattemelding.errors import (
    InvalidSkattemeldingImportError,
    SkattemeldingAnswerRequiredError,
    SkattemeldingAttachmentInvalidError,
    SkattemeldingAttachmentNotFoundError,
    SkattemeldingChangedError,
    SkattemeldingConfirmationRequiredError,
    SkattemeldingFilingNotFoundError,
    SkattemeldingNotAvailableError,
    SkattemeldingNotReadyError,
    SkattemeldingNotSubmittableError,
    SkattemeldingValidationJobNotFoundError,
    SkattemeldingYearNotSupportedError,
)

# Errors this module knows how to render. Every hierarchy is handled the same
# way; keeping one table means a new error cannot be given a status code in one
# place and forgotten in another. Optional plugins add their own hierarchies
# through :func:`register_plugin_errors`.
HandledError = (
    IdentityError
    | LedgerError
    | FakturaError
    | ProduktError
    | TilbudError
    | LeverandorError
    | PeppolError
    | MottakError
    | BrregError
    | FeedbackError
    | OperatorError
    | ServerErrorLogError
    | StatusError
    | TimerError
    | WebhookError
    | NotificationError
    | ByraaError
    | PasskeyError
    | OAuthMcpError
)

_HANDLED_ERROR_BASES: list[type[Exception]] = [
    IdentityError,
    LedgerError,
    FakturaError,
    ProduktError,
    TilbudError,
    LeverandorError,
    PeppolError,
    MottakError,
    BrregError,
    FeedbackError,
    OperatorError,
    ServerErrorLogError,
    StatusError,
    TimerError,
    WebhookError,
    NotificationError,
    ByraaError,
    PasskeyError,
    OAuthMcpError,
]


def register_plugin_errors(
    bases: tuple[type[Exception], ...],
    statuses: dict[type[Exception], int],
) -> None:
    """Register domain error hierarchies and HTTP status mappings from a plugin."""
    for base in bases:
        if base not in _HANDLED_ERROR_BASES:
            _HANDLED_ERROR_BASES.append(base)
    _STATUS_BY_ERROR.update(statuses)


def is_handled_error(exc: BaseException) -> bool:
    """Whether ``exc`` belongs to a registered core or plugin error hierarchy."""
    return isinstance(exc, tuple(_HANDLED_ERROR_BASES))


_STATUS_BY_ERROR: dict[type[Exception], int] = {
    # --- Identity ---
    InvalidCredentialsError: status.HTTP_401_UNAUTHORIZED,
    AccountLockedError: status.HTTP_429_TOO_MANY_REQUESTS,
    AccountDisabledError: status.HTTP_403_FORBIDDEN,
    # 404, not 403: a non-member must not learn whether the organization exists.
    NotAMemberError: status.HTTP_404_NOT_FOUND,
    PermissionDeniedError: status.HTTP_403_FORBIDDEN,
    TwoFactorRequiredError: status.HTTP_403_FORBIDDEN,
    EmailVerificationRequiredError: status.HTTP_403_FORBIDDEN,
    LastOwnerError: status.HTTP_409_CONFLICT,
    EmailAlreadyRegisteredError: status.HTTP_409_CONFLICT,
    InvalidEmailError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFullNameError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    WeakPasswordError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NoPasswordSetError: status.HTTP_409_CONFLICT,
    UnverifiedProviderEmailError: status.HTTP_403_FORBIDDEN,
    # Only ever a marker on a redirect from the callback, never a JSON body,
    # but mapped like its siblings so a future caller cannot make it a 500.
    NoLinkedAccountError: status.HTTP_403_FORBIDDEN,
    IdentityAlreadyLinkedError: status.HTTP_409_CONFLICT,
    # 404 like every other thing that is not yours to name.
    IdentityNotFoundError: status.HTTP_404_NOT_FOUND,
    LastSignInMethodError: status.HTTP_409_CONFLICT,
    # 409: the request is well-formed, and what refuses it is how the account
    # signs in. Its subclass for a Google or Microsoft login inherits this, and
    # is only ever a marker on a redirect anyway.
    BankidAccountError: status.HTTP_409_CONFLICT,
    # 400, like every other unusable token.
    InvalidProviderSignupError: status.HTTP_400_BAD_REQUEST,
    InvalidInvitationError: status.HTTP_400_BAD_REQUEST,
    # 404, like every other record that belongs to another company: naming
    # an id you do not have must not confirm that somebody else does.
    InvitationNotFoundError: status.HTTP_404_NOT_FOUND,
    InvitationEmailMismatchError: status.HTTP_403_FORBIDDEN,
    # 404 for somebody else's session, like every other id that is not yours.
    SessionNotFoundError: status.HTTP_404_NOT_FOUND,
    # 403 and never 401, for either: the caller is signed in, and a 401 makes
    # the frontend send them to the login page with the deletion half done.
    ReauthenticationRequiredError: status.HTTP_403_FORBIDDEN,
    ReauthenticationFailedError: status.HTTP_403_FORBIDDEN,
    # 409: well-formed, and refused by the state of the books the person owns.
    ErasureBlockedError: status.HTTP_409_CONFLICT,
    # Deleting a company while an import writes into it, and opening deleted
    # books again whose orgnr somebody else has confirmed since: both are the
    # state of the books, not the request.
    CompanyClosureBlockedError: status.HTTP_409_CONFLICT,
    CompanyNameMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ReopenBlockedError: status.HTTP_409_CONFLICT,
    # 400 for every unusable confirmation or reset link, like an invitation.
    InvalidEmailTokenError: status.HTTP_400_BAD_REQUEST,
    EmailAlreadyVerifiedError: status.HTTP_409_CONFLICT,
    ReleasedEmailMissingError: status.HTTP_409_CONFLICT,
    # 429, the status the login lockout uses: the same per-account throttle,
    # on the mail side.
    AccountMailRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    AuthRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    InvitationRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    # 400: missing or rejected Turnstile bot-protection challenge on public forms.
    TurnstileVerificationError: status.HTTP_400_BAD_REQUEST,
    # 503: the request is fine and so is the account; this deployment simply
    # has no way to deliver a link.
    EmailDeliveryUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- Two-factor authentication (TOTP) ---
    # 503 when TOTP_ENCRYPTION_KEY is missing or invalid: fail closed rather
    # than storing secrets in plaintext or bypassing 2FA.
    TotpNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # 409 for state conflicts on the caller's own account.
    TotpAlreadyEnabledError: status.HTTP_409_CONFLICT,
    TotpNotEnabledError: status.HTTP_409_CONFLICT,
    TotpNotPendingError: status.HTTP_409_CONFLICT,
    # 422 while signed in on /konto/ (never 401, which looks like a dead session).
    TotpConfirmationFailedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 401 during step-2 login verification.
    InvalidTotpCodeError: status.HTTP_401_UNAUTHORIZED,
    InvalidTotpChallengeError: status.HTTP_401_UNAUTHORIZED,
    # --- Idempotent retries (Idempotency-Key) ---
    InvalidIdempotencyKeyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    IdempotencyNotSupportedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    IdempotencyConflictError: status.HTTP_409_CONFLICT,
    IdempotencyInProgressError: status.HTTP_409_CONFLICT,
    # --- Mobile biometric device sign-in ---
    InvalidBiometricKeyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    BiometricDeviceLimitError: status.HTTP_409_CONFLICT,
    BiometricDeviceNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidBiometricDeviceError: status.HTTP_401_UNAUTHORIZED,
    InvalidBiometricChallengeError: status.HTTP_401_UNAUTHORIZED,
    InvalidBiometricSignatureError: status.HTTP_401_UNAUTHORIZED,
    # --- Keys for agents and integrations ---
    # 401 only for the two an agent fixes by itself: refresh an expired access
    # token, exchange a connection key it sent too early. Everything else is a
    # refusal the agent has to report rather than retry.
    InvalidAgentTokenError: status.HTTP_401_UNAUTHORIZED,
    NotAnAccessTokenError: status.HTTP_401_UNAUTHORIZED,
    # 400 for every unusable grant, as OAuth's token endpoint answers; the
    # subclasses keep their own codes, which is what says whether to refresh,
    # ask for a new key, or give up.
    InvalidGrantError: status.HTTP_400_BAD_REQUEST,
    AgentAccessDisabledError: status.HTTP_403_FORBIDDEN,
    NotForAgentKeysError: status.HTTP_403_FORBIDDEN,
    MissingScopeError: status.HTTP_403_FORBIDDEN,
    AgentKeyRequiredError: status.HTTP_403_FORBIDDEN,
    InvalidAgentScopeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 404 like every other record that is not yours to name.
    AgentKeyNotFoundError: status.HTTP_404_NOT_FOUND,
    AgentRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    # A server's integration key: 401 for a secret that opens nothing, as for
    # any bearer token; 403 for a live key used from the wrong address or on a
    # route outside its purpose; 422 for addresses that cannot be listed.
    InvalidIntegrationKeyError: status.HTTP_401_UNAUTHORIZED,
    IntegrationKeyWrongAddressError: status.HTTP_403_FORBIDDEN,
    NotForIntegrationKeysError: status.HTTP_403_FORBIDDEN,
    InvalidIntegrationAddressError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Feedback from anybody (docs/feedback.md) ---
    InvalidFeedbackError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidStatusIncidentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    StatusIncidentNotFoundError: status.HTTP_404_NOT_FOUND,
    # 404 for a reference never given out, withdrawn, or past its time alike:
    # the reference is the only thing that names an item.
    FeedbackNotFoundError: status.HTTP_404_NOT_FOUND,
    # The hour's cap on everybody's feedback together, and the cap on unread
    # items. 503 for the second, because waiting the hour does not help.
    FeedbackBusyError: status.HTTP_429_TOO_MANY_REQUESTS,
    FeedbackInboxFullError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- E-faktura over Peppol (docs/integrations/peppol.md) ---
    # 503: the deployment has no access point, which no retry will change and
    # no person using Myntos can fix.
    PeppolNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # 404 like every sub-resource: the invoice exists, a send of it does not,
    # or the incoming EHF belongs to another company.
    TransmissionNotFoundError: status.HTTP_404_NOT_FOUND,
    IncomingInvoiceNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409 for every step still missing on the way to a send or receive: the
    # company not confirmed or registered, another set of books or access point
    # holding receiving for this orgnr, the document a draft or without a buyer
    # orgnr, sent or booked once already, dismissed, or a customer the network
    # cannot reach.
    CompanyNotConfirmedError: status.HTTP_409_CONFLICT,
    CompanyAddressMissingError: status.HTTP_409_CONFLICT,
    NotRegisteredError: status.HTTP_409_CONFLICT,
    ReceivingAlreadyClaimedError: status.HTTP_409_CONFLICT,
    ReceivingConflictError: status.HTTP_409_CONFLICT,
    NotSendableError: status.HTTP_409_CONFLICT,
    AlreadySentError: status.HTTP_409_CONFLICT,
    RecipientNotOnPeppolError: status.HTTP_409_CONFLICT,
    EhfMonthlyLimitError: status.HTTP_429_TOO_MANY_REQUESTS,
    IncomingInvoiceAlreadyBookedError: status.HTTP_409_CONFLICT,
    IncomingInvoiceDismissedError: status.HTTP_409_CONFLICT,
    # 422: what the booking request sent (e.g. non-NOK currency without an
    # explicit NOK amount) cannot be posted as given.
    IncomingInvoiceInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 502: the access point refused what Myntos wrote, could not be reached,
    # or did not answer a send in time. The request was fine; what we asked on
    # its behalf was not, and the uncertain one is said apart because sending
    # again might send twice.
    AccessPointRefusedError: status.HTTP_502_BAD_GATEWAY,
    AccessPointUnavailableError: status.HTTP_502_BAD_GATEWAY,
    SendUncertainError: status.HTTP_502_BAD_GATEWAY,
    # --- The operator's page and the error log (docs/operator.md) ---
    # 404 when the deployment has no operator key: there is no page to open.
    OperatorPageOffError: status.HTTP_404_NOT_FOUND,
    NotTheOperatorError: status.HTTP_401_UNAUTHORIZED,
    ServerErrorNotFoundError: status.HTTP_404_NOT_FOUND,
    # --- Requests that wait for a person's approval ---
    ApprovalNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409: well-formed, and refused by the state the request is already in.
    ApprovalNotPendingError: status.HTTP_409_CONFLICT,
    ApprovalChangedError: status.HTTP_409_CONFLICT,
    NotYourAgentError: status.HTTP_403_FORBIDDEN,
    ApprovalTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    TooManyPendingApprovalsError: status.HTTP_429_TOO_MANY_REQUESTS,
    AttachmentsNotAcceptedError: status.HTTP_409_CONFLICT,
    FilingIsDoneOnThePageError: status.HTTP_409_CONFLICT,
    IdPortenLoginRequiredError: status.HTTP_409_CONFLICT,
    AlreadyFiledError: status.HTTP_409_CONFLICT,
    # --- Accounting core ---
    # Same reasoning as NotAMemberError: another organization's company is
    # indistinguishable from one that does not exist.
    CompanyNotFoundError: status.HTTP_404_NOT_FOUND,
    VoucherNotFoundError: status.HTTP_404_NOT_FOUND,
    AttachmentNotFoundError: status.HTTP_404_NOT_FOUND,
    ReadingNotFoundError: status.HTTP_404_NOT_FOUND,
    PartyNotFoundError: status.HTTP_404_NOT_FOUND,
    # 404 for the same reason as every other sub-resource: an account belonging
    # to the company next door is indistinguishable from one that never existed.
    BankAccountNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateCompanyError: status.HTTP_409_CONFLICT,
    DuplicatePartyError: status.HTTP_409_CONFLICT,
    # 409: the number is a perfectly good one, the company simply already has it.
    DuplicateBankAccountError: status.HTTP_409_CONFLICT,
    # 409: well-formed, and refused by the state the company is in; the way to
    # move the primary marking is to promote another account, not to clear this.
    PrimaryBankAccountRequiredError: status.HTTP_409_CONFLICT,
    # 409: the request was well-formed and the caller may well be entitled to
    # these books: another organization simply confirmed the same orgnr first.
    # The frontend branches on the code to offer the way out, so this one must
    # stay distinguishable from DuplicateCompanyError.
    CompanyAlreadyClaimedError: status.HTTP_409_CONFLICT,
    # 409 for the same reason: the request is well-formed, and what refuses it
    # is the state the company is already in. Confirming ownership settles the
    # orgnr, so the only way past this is a new set of books.
    CompanyOrgnrLockedError: status.HTTP_409_CONFLICT,
    # 409: well-formed request refused because this profile is a private
    # individual without a 9-digit Norwegian organisasjonsnummer.
    CompanyOrgnrRequiredError: status.HTTP_409_CONFLICT,
    # 422: a private individual without an orgnr must supply their postal address.
    PrivateAddressRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422 for an out-of-range year; 409 for every state-based refusal (closed
    # year, standing opening balance, existing entries before the target year,
    # dissolved company, or running SAF-T import).
    InvalidFirstFinancialYearError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    FirstFinancialYearChangeBlockedError: status.HTTP_409_CONFLICT,
    FirstFinancialYearClosedYearError: status.HTTP_409_CONFLICT,
    FirstFinancialYearOpeningExistsError: status.HTTP_409_CONFLICT,
    FirstFinancialYearEntriesExistError: status.HTTP_409_CONFLICT,
    # 403, not 404: the company is one the caller can see, and what is missing
    # is the right to act for it in Altinn.
    NotAuthorizedForPartyError: status.HTTP_403_FORBIDDEN,
    # 500: the company's kontoplan is missing an account we seed, which is our
    # problem to fix and not something the user can act on.
    ChartIncompleteError: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ClosedFinancialYearError: status.HTTP_409_CONFLICT,
    PeriodLockedError: status.HTTP_409_CONFLICT,
    PeriodLockConflictError: status.HTTP_409_CONFLICT,
    AlreadyReversedError: status.HTTP_409_CONFLICT,
    InvalidOrgnrError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidCountryCodeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidPeriodMonthError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnlockReasonRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidReportPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidReconciliationPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidTaxBookingError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidBankAccountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidCashFlowImportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAmountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnknownCashFlowTypeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnknownTaxCodeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PeriodOutsideBooksError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: a code with no rate on the date, in a year brought over from the
    # previous program whose files never used it (ledger.service.open_earlier_years).
    TaxRateNotFoundError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedDocumentError: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    DocumentTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    ArchiveDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidArchiveDocumentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Bank import ---
    # 404 for a statement or a line belonging to the company next door, for the
    # reason every other sub-resource gives.
    BankStatementNotFoundError: status.HTTP_404_NOT_FOUND,
    BankLineNotFoundError: status.HTTP_404_NOT_FOUND,
    BankRuleNotFoundError: status.HTTP_404_NOT_FOUND,
    # 422: the file is well-formed HTTP and refused for what it says. Each has
    # its own code, because the page answers each one differently: an unknown
    # account links to /organisasjon/#selskap, an unbalanced file asks for a
    # fresh download.
    InvalidBankStatementError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnbalancedBankStatementError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedStatementCurrencyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnknownStatementAccountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    BankMatchMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidBankRuleError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    BankRuleNotMatchedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 409: refused by what is already stored, not by the request itself.
    BankStatementConflictError: status.HTTP_409_CONFLICT,
    BankLineAlreadyMatchedError: status.HTTP_409_CONFLICT,
    VoucherAlreadyMatchedError: status.HTTP_409_CONFLICT,
    OpenBankingNotConfiguredError: status.HTTP_503_SERVICE_UNAVAILABLE,
    OpenBankingRemoteError: status.HTTP_502_BAD_GATEWAY,
    OpenBankingNotFoundError: status.HTTP_404_NOT_FOUND,
    OpenBankingOcrNotSupportedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    OpenBankingPlanRequiredError: status.HTTP_403_FORBIDDEN,
    OpenBankingFeeAgreementRequiredError: status.HTTP_403_FORBIDDEN,
    OpenBankingOnboardingRequiredError: status.HTTP_409_CONFLICT,
    OpenBankingConsentRequiredError: status.HTTP_409_CONFLICT,
    OpenBankingConflictError: status.HTTP_409_CONFLICT,
    OpenBankingRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    # --- Kontoplan ---
    # 404 like every sub-resource: another company's account does not exist.
    AccountNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateAccountError: status.HTTP_409_CONFLICT,
    # 409: a well-formed request refused by what the account already carries
    # (history, or being one Myntos refers to by number).
    AccountInUseError: status.HTTP_409_CONFLICT,
    # 409: the account exists and is switched off; switching it on is the fix.
    InactiveAccountError: status.HTTP_409_CONFLICT,
    InvalidAccountNumberError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidGroupingError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: the code is real, and this company may not use it on that date.
    TaxCodeNotAllowedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidVatPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidCompositeEntryError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 409: the category exists, and these books have not switched on the
    # add-on it belongs to. A setting stands in the way, not the request.
    SegmentNotEnabledError: status.HTTP_409_CONFLICT,
    # --- Dimensions: avdelinger, prosjekter, driftsgrener ---
    # 404 like every sub-resource: another company's value does not exist.
    DimensionNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateDimensionError: status.HTTP_409_CONFLICT,
    # 409: lines carry it, so it is switched off rather than deleted.
    DimensionInUseError: status.HTTP_409_CONFLICT,
    # 409: it exists and is switched off; switching it on is the fix.
    InactiveDimensionError: status.HTTP_409_CONFLICT,
    InvalidDimensionError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Fakturering ---
    InvoiceNotFoundError: status.HTTP_404_NOT_FOUND,
    # 404 on the XML resource, not on the invoice: the document exists, the
    # e-invoice does not exist yet.
    EhfNotAvailableError: status.HTTP_404_NOT_FOUND,
    # 409: the request was well-formed and the document is simply past the point
    # where it could be changed or credited again.
    InvoiceNotDraftError: status.HTTP_409_CONFLICT,
    AlreadyCreditedError: status.HTTP_409_CONFLICT,
    NotCreditableError: status.HTTP_409_CONFLICT,
    # 409: a draft, a kreditnota or a credited invoice is owed nothing, and no
    # payment changes that. 422 for the two that are about the payment itself:
    # another date or another amount is the fix.
    NotPayableError: status.HTTP_409_CONFLICT,
    PaymentExceedsOutstandingError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PaymentInFutureError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PaymentNotFoundError: status.HTTP_404_NOT_FOUND,
    # 404 for another company's or missing reminder; 409 when the invoice state
    # cannot take a reminder or write-off; 422 when fee, deadline, or date
    # breaches statutory rules.
    ReminderNotFoundError: status.HTTP_404_NOT_FOUND,
    ReminderNotAllowedError: status.HTTP_409_CONFLICT,
    InvalidReminderError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvoiceNotWritableOffError: status.HTTP_409_CONFLICT,
    InvalidWriteOffError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: the invoice does not meet bokføringsforskriften § 5-1. The body
    # carries the prose; the interface shows the per-field list from
    # /faktura/{id}/kontroll rather than parsing this one.
    InvoiceNotCompliantError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidLineError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidDiscountError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidLanguageError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidPdfStyleError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CreditExceedsInvoiceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    LogoNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidLogoError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    RecurringInvoiceNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidRecurringInvoiceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidNumberSeriesError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NumberSeriesConflictError: status.HTTP_409_CONFLICT,
    InvalidInvoiceDateError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvoiceDateChangeNotAllowedError: status.HTTP_409_CONFLICT,
    NotACustomerError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedCurrencyError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidExchangeRateError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ExchangeRateUnavailableError: status.HTTP_502_BAD_GATEWAY,
    NotRefundableError: status.HTTP_409_CONFLICT,
    RefundExceedsCreditNoteError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedSalesTaxCodeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Produktregister ---
    ProductNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateProductError: status.HTTP_409_CONFLICT,
    InvalidProductError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Tilbud og ordrebekreftelse ---
    QuoteNotFoundError: status.HTTP_404_NOT_FOUND,
    QuoteNotEditableError: status.HTTP_409_CONFLICT,
    QuoteNotDeletableError: status.HTTP_409_CONFLICT,
    QuoteAlreadyInvoicedError: status.HTTP_409_CONFLICT,
    InvalidQuoteTransitionError: status.HTTP_409_CONFLICT,
    InvalidQuoteError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Leverandørfakturaer og leverandørforskudd (leverandørreskontro) ---
    SupplierInvoiceNotFoundError: status.HTTP_404_NOT_FOUND,
    NotASupplierError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidSupplierInvoiceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SupplierInvoiceNotPayableError: status.HTTP_409_CONFLICT,
    SupplierInvoiceAlreadyReversedError: status.HTTP_409_CONFLICT,
    SupplierInvoiceHasPaymentsError: status.HTTP_409_CONFLICT,
    SupplierPrepaymentNotFoundError: status.HTTP_404_NOT_FOUND,
    SupplierPrepaymentApplicationNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidSupplierPrepaymentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PrepaymentSupplierMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PrepaymentExceedsRemainingError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PrepaymentAlreadyReversedError: status.HTTP_409_CONFLICT,
    PrepaymentHasApplicationsError: status.HTTP_409_CONFLICT,
    PrepaymentApplicationAlreadyReversedError: status.HTTP_409_CONFLICT,
    # --- Attestering (innkjøps- og utgiftsgodkjenning) ---
    ApprovalRuleNotFoundError: status.HTTP_404_NOT_FOUND,
    ApprovalRequestNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidApprovalError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ApprovalConflictError: status.HTTP_409_CONFLICT,
    ApprovalForbiddenError: status.HTTP_403_FORBIDDEN,
    AlreadyApprovedByUserError: status.HTTP_409_CONFLICT,
    ApprovalRequiredBeforePaymentError: status.HTTP_409_CONFLICT,
    # --- MVA-melding ---
    # 404 like every other sub-resource: another company's filing does not exist.
    FilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AdjustmentNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidAdjustmentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedCategoryError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: the ledger holds a code the melding cannot carry. The person has to
    # change a voucher, not retry.
    MeldingNotBuildableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 409 for the states that refuse a well-formed request: not registered, the
    # period still running, a filing past the point of sending, and a ledger
    # that moved after the check. The last one is the important one: the
    # answer is to look again, and the frontend branches on its code to say so.
    NotVatRegisteredError: status.HTTP_409_CONFLICT,
    PeriodNotOverError: status.HTTP_409_CONFLICT,
    FilingNotSubmittableError: status.HTTP_409_CONFLICT,
    MeldingChangedError: status.HTTP_409_CONFLICT,
    NothingNewToFileError: status.HTTP_409_CONFLICT,
    # 502: Skatteetaten or Altinn refused or could not be reached.
    SubmissionFailedError: status.HTTP_502_BAD_GATEWAY,
    # --- Skattemelding ---
    # The MVA-melding's choices, for the same reasons: another company's
    # filing is not found; a year Myntos has no schema for, or one still
    # running, and an unconfirmed figure are the request's fault; the books'
    # own state (a feil in the review, books that moved after the check, a
    # filing past sending) refuses a well-formed request.
    SkattemeldingFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    SkattemeldingYearNotSupportedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingAnswerRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidSkattemeldingImportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Skatteetaten's state, not the request's: still preparing the melding, or
    # refusing to for this company.
    SkattemeldingNotAvailableError: status.HTTP_409_CONFLICT,
    SkattemeldingNotReadyError: status.HTTP_409_CONFLICT,
    SkattemeldingNotSubmittableError: status.HTTP_409_CONFLICT,
    SkattemeldingChangedError: status.HTTP_409_CONFLICT,
    # --- SAF-T ---
    # 404: the year is a thing the company does or does not have, like a filing.
    SaftYearNotFoundError: status.HTTP_404_NOT_FOUND,
    UnsupportedSaftVersionError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Reading another program's file: what was sent is the problem.
    SaftImportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # An import on the server: another company's is not found, like every
    # sub-resource; one being worked on is the state of things, not the request.
    ImportNotFoundError: status.HTTP_404_NOT_FOUND,
    ImportedDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    ImportBusyError: status.HTTP_409_CONFLICT,
    ImportNotPostableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Inngående balanse og årsavslutning ---
    FinancialYearNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409 for every refusal that comes from the state the books are in rather
    # than from what was sent: a year that is closed or not over, an opening
    # balance already standing, a voucher that is corrected elsewhere.
    OpeningBalanceNotAllowedError: status.HTTP_409_CONFLICT,
    OpeningBalanceExistsError: status.HTTP_409_CONFLICT,
    NoOpeningBalanceError: status.HTTP_409_CONFLICT,
    YearNotReopenableError: status.HTTP_409_CONFLICT,
    CannotReverseHereError: status.HTTP_409_CONFLICT,
    WindingUpConflictError: status.HTTP_409_CONFLICT,
    # 422: what was sent cannot be posted as it is. The two carrying findings
    # are answered by their routes with the list rather than through here.
    InvalidOpeningBalanceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    YearNotClosableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # A manual voucher's findings, answered by its routes with the list like
    # the two above. Its not-found is the ledger's VoucherNotFoundError, 404.
    InvalidManualVoucherError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidSaldobalanseError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ReopeningReasonRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWindingUpDateError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # The farm's count and private uttak: each refusal a subclass of one of
    # these, so the code says which list (count_exists, no_uttak, …).
    FarmListConflictError: status.HTTP_409_CONFLICT,
    FarmListInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFarmTaxCardError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Budsjett ---
    BudgetNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidBudgetError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NoPriorYearDataError: status.HTTP_409_CONFLICT,
    # --- Anleggsregister og avskrivning ---
    # 404 like every sub-resource: another company's asset does not exist.
    FixedAssetNotFoundError: status.HTTP_404_NOT_FOUND,
    AccountingEventNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidFixedAssetError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidOpeningSaldoError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Answered by its route with the findings, like the opening balance's.
    DepreciationNotPostableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 409 for the state of the books: a closed year behind the change, a
    # voucher already standing or missing, a later year resting on this one.
    RegisterYearClosedError: status.HTTP_409_CONFLICT,
    DepreciationExistsError: status.HTTP_409_CONFLICT,
    NoDepreciationError: status.HTTP_409_CONFLICT,
    LaterYearDepreciatedError: status.HTTP_409_CONFLICT,
    # --- Periodisering (accruals) ---
    AccrualScheduleNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidAccrualError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AccrualNothingToPostError: status.HTTP_409_CONFLICT,
    AccrualNotCancellableError: status.HTTP_409_CONFLICT,
    AccrualNothingToReverseError: status.HTTP_409_CONFLICT,
    # --- Lån og utbytte ---
    LoanNotFoundError: status.HTTP_404_NOT_FOUND,
    LoanEventNotFoundError: status.HTTP_404_NOT_FOUND,
    DividendNotFoundError: status.HTTP_404_NOT_FOUND,
    DividendPayoutNotFoundError: status.HTTP_404_NOT_FOUND,
    LoanStateError: status.HTTP_409_CONFLICT,
    DividendStateError: status.HTTP_409_CONFLICT,
    InvalidLoanDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Reise, utlegg og kjørebok ---
    TravelClaimNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidTravelClaimError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedRateYearError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    EnkDiettNotAllowedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    EnkKmCapExceededError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ClaimNotEditableError: status.HTTP_409_CONFLICT,
    ClaimNotDeletableError: status.HTTP_409_CONFLICT,
    ClaimNotApprovableError: status.HTTP_409_CONFLICT,
    ClaimNotBookableError: status.HTTP_409_CONFLICT,
    ClaimNotPayableError: status.HTTP_409_CONFLICT,
    ClaimNotReversibleError: status.HTTP_409_CONFLICT,
    # --- Enhetsregisteret ---
    UnitNotFoundError: status.HTTP_404_NOT_FOUND,
    UnitDeletedError: status.HTTP_410_GONE,
    # 502, not 500: the request was fine and we are fine; the register we asked
    # on the caller's behalf is not. The distinction decides whether an alert
    # about this is ours to act on.
    RegisterUnavailableError: status.HTTP_502_BAD_GATEWAY,
    # --- Mottatt (e-postmottak) ---
    InboxNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    InvalidWebhookSignatureError: status.HTTP_401_UNAUTHORIZED,
    InboundEmailRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    InvalidInboundEmailError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAllowedSenderError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    MailDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    MailDocumentAlreadyBookedError: status.HTTP_409_CONFLICT,
    MailDocumentDismissedError: status.HTTP_409_CONFLICT,
    MailDocumentInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Altinn 3 systembruker, Dialogporten og Skatteetaten Krav og betalinger ---
    SystemUserNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    SystemUserRequestNotFoundError: status.HTTP_404_NOT_FOUND,
    SystemUserNotApprovedError: status.HTTP_409_CONFLICT,
    SystemUserOrgnrMismatchError: status.HTTP_409_CONFLICT,
    SystemUserRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
    InvalidSystemUserResourceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SystemUserRemoteError: status.HTTP_502_BAD_GATEWAY,
    DialogNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidDialogQueryError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    DialogportenRemoteError: status.HTTP_502_BAD_GATEWAY,
    InvalidKravPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ClientDelegationsScopeMissingError: status.HTTP_502_BAD_GATEWAY,
    # --- Aksjeeierbok og aksjonærregisteroppgaven (RF-1086) ---
    ShareClassNotFoundError: status.HTTP_404_NOT_FOUND,
    ShareholderNotFoundError: status.HTTP_404_NOT_FOUND,
    ShareEventNotFoundError: status.HTTP_404_NOT_FOUND,
    AksjonaerFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AksjonaerDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateShareClassError: status.HTTP_409_CONFLICT,
    ShareClassInUseError: status.HTTP_409_CONFLICT,
    ShareholderInUseError: status.HTTP_409_CONFLICT,
    AksjonaerNotReadyError: status.HTTP_409_CONFLICT,
    AksjonaerPrefillNotFoundError: status.HTTP_409_CONFLICT,
    InvalidAksjonaerDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AksjonaerConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AksjonaerSubmissionNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AksjonaerRemoteError: status.HTTP_502_BAD_GATEWAY,
    # --- Årsregnskap til Regnskapsregisteret (RR-0002) ---
    AarsregnskapFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AarsregnskapDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    AarsregnskapNotReadyError: status.HTTP_409_CONFLICT,
    AarsregnskapChangedError: status.HTTP_409_CONFLICT,
    AarsregnskapNotSubmittableError: status.HTTP_409_CONFLICT,
    InvalidAarsregnskapDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AarsregnskapConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AarsregnskapSubmissionNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AarsregnskapRemoteError: status.HTTP_502_BAD_GATEWAY,
    # --- Timer, prosjekter og viderefakturering ---
    ProjectNotFoundError: status.HTTP_404_NOT_FOUND,
    TimeEntryNotFoundError: status.HTTP_404_NOT_FOUND,
    RebillExpenseNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateProjectCodeError: status.HTTP_409_CONFLICT,
    ProjectInUseError: status.HTTP_409_CONFLICT,
    ProjectInactiveError: status.HTTP_409_CONFLICT,
    EntryAlreadyInvoicedError: status.HTTP_409_CONFLICT,
    ExpenseAlreadyInvoicedError: status.HTTP_409_CONFLICT,
    NothingToInvoiceError: status.HTTP_409_CONFLICT,
    ProjectCustomerRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidTimerDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Utgående webhooks ---
    WebhookNotFoundError: status.HTTP_404_NOT_FOUND,
    WebhookNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    InvalidWebhookUrlError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWebhookEventsError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWebhookDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Mobilvarsler (push) ---
    PushCompanyNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidPushDeviceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Lønn og a-melding ---
    EmployeeNotFoundError: status.HTTP_404_NOT_FOUND,
    EmploymentNotFoundError: status.HTTP_404_NOT_FOUND,
    PayrollRunNotFoundError: status.HTTP_404_NOT_FOUND,
    PayslipNotFoundError: status.HTTP_404_NOT_FOUND,
    NavRefundNotFoundError: status.HTTP_404_NOT_FOUND,
    AmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateEmployeeError: status.HTTP_409_CONFLICT,
    PayrollRunStateError: status.HTTP_409_CONFLICT,
    PayrollRunConflictError: status.HTTP_409_CONFLICT,
    NavRefundStateError: status.HTTP_409_CONFLICT,
    AmeldingNotReadyError: status.HTTP_409_CONFLICT,
    AmeldingAlreadyClosedError: status.HTTP_409_CONFLICT,
    AmeldingNotFiledElsewhereError: status.HTTP_409_CONFLICT,
    InvalidPayrollDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAmeldingDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattekortRemoteError: status.HTTP_502_BAD_GATEWAY,
    AmeldingRemoteError: status.HTTP_502_BAD_GATEWAY,
    PayrollPiiNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    SkattekortNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AmeldingNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- Betalingsoppgjør og dagsoppgjør (Z-rapport) ---
    OppgjorError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidOppgjorError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedSettlementFormatError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnbalancedZReportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Verdipapirer, formuesverdier og skattemelding-vedlegg ---
    OwnedSecurityNotFoundError: status.HTTP_404_NOT_FOUND,
    FormueValuationNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidOwnedSecurityError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFormueValuationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingAttachmentNotFoundError: status.HTTP_404_NOT_FOUND,
    SkattemeldingAttachmentInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingValidationJobNotFoundError: status.HTTP_404_NOT_FOUND,
    # --- Ferie, fravær og NAV Inntektsmelding ---
    AbsenceNotFoundError: status.HTTP_404_NOT_FOUND,
    InntektsmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    NavForespoerselNotFoundError: status.HTTP_404_NOT_FOUND,
    NavSykmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    AbsenceOverlapError: status.HTTP_409_CONFLICT,
    AbsenceStateError: status.HTTP_409_CONFLICT,
    NavInntektsmeldingStateError: status.HTTP_409_CONFLICT,
    InvalidAbsenceDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NavInntektsmeldingRemoteError: status.HTTP_502_BAD_GATEWAY,
    NavInntektsmeldingNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- Tolletaten (Altinn 3 Correspondence) ---
    CustomsAltinnRemoteError: status.HTTP_502_BAD_GATEWAY,
    # --- Byråfunksjonalitet ---
    AmlCheckNotFoundError: status.HTTP_404_NOT_FOUND,
    EngagementLetterNotFoundError: status.HTTP_404_NOT_FOUND,
    ChecklistNotFoundError: status.HTTP_404_NOT_FOUND,
    ChecklistItemNotFoundError: status.HTTP_404_NOT_FOUND,
    VoucherCommentNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidByraaDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Passnøkler (WebAuthn / FIDO2) ---
    PasskeyNotFoundError: status.HTTP_404_NOT_FOUND,
    PasskeyChallengeError: status.HTTP_400_BAD_REQUEST,
    InvalidPasskeyPayloadError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PasskeyVerificationError: status.HTTP_401_UNAUTHORIZED,
    PasskeyLimitError: status.HTTP_409_CONFLICT,
    DuplicatePasskeyError: status.HTTP_409_CONFLICT,
    # --- OAuth 2.1 + MCP + Sandkasse ---
    OAuthClientNotFoundError: status.HTTP_404_NOT_FOUND,
    SandboxNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidOAuthRequestError: status.HTTP_400_BAD_REQUEST,
    InvalidAuthCodeError: status.HTTP_400_BAD_REQUEST,
    InvalidPkceVerifierError: status.HTTP_400_BAD_REQUEST,
    InvalidSandboxRequestError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SandboxLimitError: status.HTTP_409_CONFLICT,
}

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")

_logger = logging.getLogger(__name__)


def error_code(error: type[Exception]) -> str:
    """``InvalidInvitationError`` → ``invalid_invitation``."""
    name = error.__name__.removesuffix("Error")
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def error_catalog() -> list[tuple[str, int, str]]:
    """Sorted list of ``(code, http_status, description)`` for ``GET /api/v1/meta/errors``.

    Derived directly from ``_STATUS_BY_ERROR`` so the published error catalog
    cannot drift from what :func:`domain_error_handler` actually returns.
    """
    seen: dict[str, tuple[int, str]] = {}
    for err_cls, http_status in _STATUS_BY_ERROR.items():
        code = error_code(err_cls)
        doc = (err_cls.__doc__ or "").strip().splitlines()[0] if err_cls.__doc__ else ""
        seen.setdefault(code, (http_status, doc))
    # Add transport-level codes emitted outside ``_STATUS_BY_ERROR``.
    seen.setdefault(
        "approval_pending", (status.HTTP_202_ACCEPTED, "Held for human approval on /godkjenning/.")
    )
    seen.setdefault(
        "request_too_large",
        (status.HTTP_413_CONTENT_TOO_LARGE, "Request body exceeds the route's size limit."),
    )
    seen.setdefault(
        "internal_error", (status.HTTP_500_INTERNAL_SERVER_ERROR, "Unexpected server failure.")
    )
    return sorted((code, st, desc) for code, (st, desc) in seen.items())


def status_for(error: Exception) -> int:
    """The status code for ``error``, walking up its base classes.

    Walking the MRO means a new subclass inherits a sensible code instead of
    silently becoming a 500, and 400 is the fallback for anything genuinely
    unmapped, because every error in these hierarchies describes a rejected
    request.
    """
    for candidate in type(error).__mro__:
        if candidate in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[candidate]
    return status.HTTP_400_BAD_REQUEST


def _route_template(request: Request) -> str | None:
    """``"PUT /api/v1/companies/{company_id}/peppol/mottak"``, never carrying ids."""
    route = getattr(request.scope.get("route"), "path", None)
    return f"{request.method} {route}" if isinstance(route, str) and route else None


def _validation_summary(exc: RequestValidationError) -> str:
    """Location and Pydantic error type only, never the rejected input values."""
    parts: list[str] = []
    for item in exc.errors()[:5]:
        loc = ".".join(str(segment) for segment in item.get("loc", ())) or "request"
        kind = str(item.get("type") or "invalid")
        parts.append(f"{loc}:{kind}")
    return ", ".join(parts) or "invalid"


async def http_error_handler(request: Request, exc: Exception) -> Response:
    """Log every FastAPI/Starlette HTTPException so 5xx gateway errors never vanish.

    Routes that raise ``HTTPException(502/503)`` directly (for instance Altinn,
    Skatteetaten, or OIDC startup) bypass :func:`domain_error_handler`. Logging
    5xx at ERROR with the route template ensures they reach both the journal
    and ``/drift/`` without carrying user data or request IDs; 4xx refusals log
    at WARNING in the journal only.
    """
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - registered for this type
        raise exc
    route = _route_template(request)
    if exc.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        _logger.error(
            "HTTP %d error on %s",
            exc.status_code,
            route or f"{request.method} <unmatched>",
            exc_info=exc,
            extra={ROUTE_ATTRIBUTE: route},
        )
    elif exc.status_code >= status.HTTP_400_BAD_REQUEST:
        _logger.warning(
            "HTTP %d refusal on %s",
            exc.status_code,
            route or f"{request.method} <unmatched>",
        )
    lang = current_language()
    if lang == "en" and isinstance(exc.detail, str):
        translated = translate_http_detail(exc.detail, language=lang)
        if translated != exc.detail:
            exc = StarletteHTTPException(
                status_code=exc.status_code,
                detail=str(translated),
                headers=exc.headers,
            )
    return await http_exception_handler(request, exc)


def _sanitized_validation_error(exc: RequestValidationError) -> RequestValidationError:
    """Strip all request input values and error messages before logging.

    Python's logging formatter calls ``str(exc)`` when rendering ``exc_info``,
    and FastAPI's ``RequestValidationError`` embeds raw ``'input'`` values
    (passwords, national IDs, API keys, feedback text). Passing a stripped copy
    keeps ``fastapi.exceptions.RequestValidationError`` as the recorded type
    without ever writing request payloads to the journal.
    """
    stripped = [
        {
            "loc": item.get("loc", ()),
            "type": str(item.get("type") or "invalid"),
        }
        for item in exc.errors()[:10]
    ]
    return RequestValidationError(errors=stripped)


def _safe_log_path(path: str, route: str | None) -> str:
    """Redact raw paths carrying anonymous feedback references in journal logs."""
    if path.startswith("/api/v1/tilbakemeldinger"):
        return route or "/api/v1/tilbakemeldinger/<redacted>"
    return path


def _localize_validation_issue(item: dict[str, object], *, language: str) -> dict[str, object]:
    """Localize one FastAPI/Pydantic 422 issue ``msg`` while preserving ``loc`` and ``type``."""
    raw_msg = item.get("msg")
    if not isinstance(raw_msg, str):
        return item
    issue_type = str(item.get("type") or "")
    raw_ctx = item.get("ctx")
    ctx: dict[str, object] = raw_ctx if isinstance(raw_ctx, dict) else {}

    # Strip Pydantic's noisy "Value error, " prefix on custom validator messages.
    if issue_type == "value_error" and raw_msg.startswith("Value error, "):
        stripped = raw_msg.removeprefix("Value error, ").strip()
        if language == "en":
            translated = translate_http_detail(stripped, language="en")
            return {**item, "msg": str(translated)}
        if stripped.startswith("value is not a valid email address"):
            return {**item, "msg": "Skriv inn en gyldig e-postadresse."}
        return {**item, "msg": stripped}

    if language == "en":
        if issue_type == "value_error":
            translated = translate_http_detail(raw_msg, language="en")
            if translated != raw_msg:
                return {**item, "msg": str(translated)}
        return item

    # Norwegian Bokmål translations for Pydantic's built-in English validation types.
    nb_msg: str | None = None
    if issue_type == "missing":
        nb_msg = "Feltet må fylles ut."
    elif issue_type == "string_too_short" and "min_length" in ctx:
        nb_msg = f"Må være minst {ctx['min_length']} tegn."
    elif issue_type == "string_too_long" and "max_length" in ctx:
        nb_msg = f"Kan være høyst {ctx['max_length']} tegn."
    elif issue_type == "string_pattern_mismatch":
        nb_msg = "Ugyldig format."
    elif issue_type == "greater_than" and "gt" in ctx:
        nb_msg = f"Må være større enn {ctx['gt']}."
    elif issue_type == "greater_than_equal" and "ge" in ctx:
        nb_msg = f"Må være minst {ctx['ge']}."
    elif issue_type == "less_than" and "lt" in ctx:
        nb_msg = f"Må være mindre enn {ctx['lt']}."
    elif issue_type == "less_than_equal" and "le" in ctx:
        nb_msg = f"Kan være høyst {ctx['le']}."
    elif issue_type in {"int_parsing", "int_type"}:
        nb_msg = "Må være et heltall."
    elif issue_type in {"decimal_parsing", "decimal_type", "float_parsing", "float_type"}:
        nb_msg = "Må være et gyldig tall."
    elif issue_type in {"date_parsing", "date_from_datetime_parsing", "date_type"}:
        nb_msg = "Oppgi en gyldig dato."
    elif issue_type in {"datetime_parsing", "datetime_from_date_parsing", "datetime_type"}:
        nb_msg = "Oppgi en gyldig dato og klokkeslett."
    elif issue_type in {"bool_parsing", "bool_type"}:
        nb_msg = "Ugyldig verdi."
    elif issue_type == "json_invalid":
        nb_msg = "Ugyldig JSON-format i forespørselen."
    elif issue_type in {"literal_error", "enum"}:
        nb_msg = "Ugyldig valg."
    elif issue_type in {"list_type", "dict_type", "model_type"}:
        nb_msg = "Ugyldig datastruktur i forespørselen."
    elif raw_msg.startswith("value is not a valid email address"):
        nb_msg = "Skriv inn en gyldig e-postadresse."
    elif raw_msg == "path parameter must be a canonical unsigned integer":
        nb_msg = "Ugyldig ID i adressen."

    if nb_msg is not None:
        return {**item, "msg": nb_msg}
    return item


# Unauthenticated endpoints used exclusively by external API agents/integrations
# to exchange or revoke keys (never called by first-party web/mobile apps).
_EXTERNAL_AGENT_AUTH_PATHS = frozenset({"/agent/token", "/agent/revoke"})


def _is_external_api_key_request(request: Request) -> bool:
    """Whether a 422 came from an external agent or server integration key caller.

    First-party web frontends authenticate with session cookies, mobile apps
    use unprefixed session bearer tokens, and ``/drift/`` uses ``myntos_op_``;
    none of them ever send ``myntos_at_``/``myntos_ik_``/``myntos_ck_``/
    ``myntos_rt_`` credentials or call ``/agent/token``/``/agent/revoke``.
    External AI agents and third-party integrations are outside our control and
    routinely self-correct from a 422 payload error on their next call, so
    their 422 validation refusals belong at WARNING in the journal rather than
    as ERROR alerts on ``/drift/``. Held-approval replays (``REPLAY_SCOPE``)
    stay at ERROR so schema drift between hold and approval never goes unseen.
    """
    if REPLAY_SCOPE in request.scope:
        return False
    raw_path = getattr(request.scope.get("route"), "path", None)
    if isinstance(raw_path, str) and raw_path.removeprefix("/api/v1") in _EXTERNAL_AGENT_AUTH_PATHS:
        return True
    header = request.headers.get("authorization")
    if not header:
        return False
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return False
    token = value.strip()
    return is_agent_credential(token) or is_integration_key(token)


async def validation_error_handler(request: Request, exc: Exception) -> Response:
    """Log FastAPI 422 request validation errors before returning the standard 422 JSON.

    A Pydantic/FastAPI 422 from our own web/mobile clients or approval replays
    usually indicates a frontend-to-backend contract mismatch (such as a
    missing Content-Type header or renamed field), so it logs at ERROR with the
    route template to reach ``/drift/`` without ever keeping request input
    values. External agent/integration key 422 payload mistakes log at WARNING
    in the journal only.
    """
    if not isinstance(exc, RequestValidationError):  # pragma: no cover - registered for this type
        raise exc
    route = _route_template(request)
    if _is_external_api_key_request(request):
        _logger.warning(
            "API key request validation failed on %s (%s)",
            route or f"{request.method} <unmatched>",
            _validation_summary(exc),
        )
    else:
        _logger.error(
            "request validation failed on %s (%s)",
            route or f"{request.method} <unmatched>",
            _validation_summary(exc),
            exc_info=_sanitized_validation_error(exc),
            extra={ROUTE_ATTRIBUTE: route},
        )
    lang = current_language()
    localized_errors = [
        _localize_validation_issue(dict(item), language=lang) if isinstance(item, dict) else item
        for item in exc.errors()
    ]
    return await request_validation_exception_handler(
        request, RequestValidationError(errors=localized_errors)
    )


def localized_error_detail(code: str, detail: str) -> str:
    """Localize an error ``detail`` for the active request language."""
    return translate_error_detail(code, detail, language=current_language())


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Render a handled error as JSON and log it so no failure goes unseen."""
    if not is_handled_error(exc):  # pragma: no cover - registered per type
        raise exc
    status_code = status_for(exc)
    code = error_code(type(exc))
    route = _route_template(request)
    if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        # 502/503 integration and infrastructure failures (Ademico, Skatteetaten,
        # Brreg, mail, unconfigured services) belong on /drift/ as well as in the
        # journal. Template and route carry no user data.
        _logger.error(
            "handled %d error (%s) on %s",
            status_code,
            code,
            route or f"{request.method} <unmatched>",
            exc_info=exc,
            extra={ROUTE_ATTRIBUTE: route},
        )
    else:
        # 4xx refusals are logged to the journal by status, error code and route
        # template only (never paths carrying ids or feedback references).
        _logger.warning(
            "handled %d refusal (%s) on %s",
            status_code,
            code,
            route or f"{request.method} <unmatched>",
        )
    detail = (
        str(exc) if getattr(exc, "localized", False) else localized_error_detail(code, str(exc))
    )
    response = JSONResponse(
        status_code=status_code,
        content={"detail": detail, "code": code},
    )
    if status_code == status.HTTP_401_UNAUTHORIZED:
        # RFC 9110: a 401 must say how to authenticate. "Bearer" is the machine
        # answer; browsers get a cookie and the frontend's login form.
        response.headers["WWW-Authenticate"] = "Bearer"
    if isinstance(exc, AgentRateLimitedError):
        # The per-key limit counts a rolling minute. Prefer the exact reset
        # seconds computed by check_rate_limit when available, else 60.
        rate_limit = getattr(request.state, "rate_limit", None)
        retry_after = getattr(rate_limit, "reset_seconds", 60)
        response.headers["Retry-After"] = str(max(1, int(retry_after)))
    elif isinstance(exc, FeedbackInboxFullError):
        # Until the operator has read some, which is days rather than minutes.
        response.headers["Retry-After"] = str(24 * 60 * 60)
    elif isinstance(
        exc,
        (
            FeedbackBusyError,
            InboundEmailRateLimitedError,
            AccountMailRateLimitedError,
            AuthRateLimitedError,
            InvitationRateLimitedError,
            OpenBankingRateLimitedError,
            SystemUserRateLimitedError,
        ),
    ):
        # Rolling-window throttle; callers can retry after the cooldown/hour window.
        response.headers["Retry-After"] = str(60 * 60)
    return response


async def approval_held_handler(request: Request, exc: Exception) -> JSONResponse:
    """Answer a request that was stored to wait for its key's person: 202 and where to look.

    Not an error, but raised like one, because the gate that stores it is a
    dependency and cannot answer any other way (myntos.auth.approvals). The
    ``code`` is what an agent branches on, as on a refusal, and ``Location``
    is the route that says how it went, as RFC 9110 suggests for a 202.
    """
    if not isinstance(exc, ApprovalHeld):  # pragma: no cover - registered for this type
        raise exc
    base = get_settings().frontend_base_url.rstrip("/")
    location = f"/api/v1/companies/{exc.company_id}/godkjenninger/{exc.approval_id}"
    lang = current_language()
    detail = (
        "This has not been executed yet. It is waiting for approval under Approvals in Myntos. "
        "Do not resend; poll the URL in Location for status."
        if lang == "en"
        else (
            "Dette er ikke gjort ennå. Det venter på at personen godkjenner det under "
            "Godkjenning i Myntos. Ikke send det på nytt; spør etter status på adressen i "
            "Location."
        )
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Location": location},
        content={
            "code": "approval_pending",
            "detail": detail,
            "approval_id": exc.approval_id,
            "status": "pending",
            "expires_at": as_utc(exc.expires_at).isoformat(),
            "url": f"{base}/godkjenning/#godkjenning-{exc.approval_id}",
        },
    )


async def idempotency_replayed_handler(request: Request, exc: Exception) -> Response:
    """Replay a previously completed 2xx response for a matching ``Idempotency-Key``."""
    if not isinstance(exc, IdempotencyReplayedError):  # pragma: no cover - registered for this type
        raise exc
    del request
    headers: dict[str, str] = {IDEMPOTENCY_REPLAYED_HEADER: "true"}
    if exc.location:
        headers["Location"] = exc.location
    return Response(
        content=exc.body,
        status_code=exc.status_code,
        media_type=exc.content_type,
        headers=headers,
    )


_ERROR_LOGGED_SCOPE_KEY = "_myntos_error_logged"


def _route_template_from_scope(scope: Scope) -> str | None:
    """``"GET /api/v1/companies/{company_id}/..."`` from an ASGI scope, never carrying ids."""
    route = getattr(scope.get("route"), "path", None)
    method = scope.get("method")
    if isinstance(route, str) and route and isinstance(method, str) and method:
        return f"{method} {route}"
    return None


class UnhandledErrorMiddleware:
    """Pure ASGI middleware that turns unhandled exceptions into logged 500s inside CORS.

    Using pure ASGI rather than Starlette's ``BaseHTTPMiddleware`` is load-bearing:
    ``BaseHTTPMiddleware`` returns from ``call_next()`` as soon as
    ``http.response.start`` is sent, so exceptions raised afterwards (``DbSession``
    commit failures during yield-dependency teardown, FastAPI ``BackgroundTasks``
    crashes, and mid-stream ``StreamingResponse`` errors) used to escape the
    ``try/except`` completely and go only to ``uvicorn.error``, missing ``/drift/``.

    Keeping this innermost (inside ``CORSMiddleware``) also ensures pre-header 500
    responses still receive ``Access-Control-Allow-Origin`` so browsers see the 500
    instead of a misleading CORS failure.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        with bind_request_scope(scope):
            try:
                await self.app(scope, receive, tracked_send)
            except ClientDisconnect:
                # Normal browser tab close / aborted fetch: not a server failure.
                return
            except Exception:
                route = _route_template_from_scope(scope)
                method = scope.get("method", "?")
                path = scope.get("path", "")
                scope[_ERROR_LOGGED_SCOPE_KEY] = True
                _logger.exception(
                    "unhandled error on %s %s",
                    method,
                    _safe_log_path(path, route),
                    extra={ROUTE_ATTRIBUTE: route},
                )
                if response_started:
                    # Headers are already on the wire; re-raise so the ASGI server
                    # terminates the broken stream cleanly rather than pretending 200 OK.
                    raise
                state = scope.get("state")
                request_id = state.get("request_id") if isinstance(state, dict) else None
                body: dict[str, object] = {
                    "detail": (
                        "Something went wrong on our end."
                        if current_language() == "en"
                        else "Noe gikk galt hos oss."
                    ),
                    "code": "internal_error",
                }
                if isinstance(request_id, str):
                    body["request_id"] = request_id
                response = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content=body,
                )
                await response(scope, receive, send)


class OuterErrorLoggingMiddleware:
    """Outermost pure ASGI safety net that logs failures escaping outer middlewares.

    ``security_headers_middleware``, ``CORSMiddleware``, ``BodySizeLimitMiddleware``,
    ``idempotency_middleware``, and ``request_language_middleware`` sit outside
    :class:`UnhandledErrorMiddleware`. Any exception they raise would otherwise
    reach Starlette's ``ServerErrorMiddleware`` and log only to ``uvicorn.error``,
    bypassing ``myntos.*`` and ``/drift/``. Exceptions already logged by
    :class:`UnhandledErrorMiddleware` are skipped to avoid duplicate rows.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except ClientDisconnect:
            return
        except Exception:
            if not scope.get(_ERROR_LOGGED_SCOPE_KEY):
                route = _route_template_from_scope(scope)
                method = scope.get("method", "?")
                path = scope.get("path", "")
                scope[_ERROR_LOGGED_SCOPE_KEY] = True
                _logger.exception(
                    "unhandled middleware error on %s %s",
                    method,
                    _safe_log_path(path, route),
                    extra={ROUTE_ATTRIBUTE: route},
                )
            raise
