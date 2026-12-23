"""HTTP status mappings for platform, identity, access, and communications errors."""

from __future__ import annotations

from fastapi import status

from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    InvalidSandboxRequestError,
    OAuthClientNotFoundError,
    SandboxLimitError,
    SandboxNotFoundError,
)
from myntos.auth.operator import NotTheOperatorError, OperatorPageOffError
from myntos.auth.passkeys import (
    DuplicatePasskeyError,
    InvalidPasskeyPayloadError,
    PasskeyChallengeError,
    PasskeyLimitError,
    PasskeyNotFoundError,
    PasskeyVerificationError,
)
from myntos.auth.rate_limit import DocumentEmailRateLimitedError
from myntos.domain.altinn.errors import (
    ClientDelegationsScopeMissingError,
    DialogNotFoundError,
    DialogportenRemoteError,
    InvalidSystemUserResourceError,
    SystemUserNotApprovedError,
    SystemUserNotAvailableError,
    SystemUserOrgnrMismatchError,
    SystemUserRateLimitedError,
    SystemUserRemoteError,
    SystemUserRequestNotFoundError,
)
from myntos.domain.byraa.errors import (
    AmlCheckNotFoundError,
    ChecklistItemNotFoundError,
    ChecklistNotFoundError,
    EngagementLetterNotFoundError,
    InvalidByraaDataError,
    VoucherCommentNotFoundError,
)
from myntos.domain.feedback.errors import (
    FeedbackBusyError,
    FeedbackInboxFullError,
    FeedbackNotFoundError,
    InvalidFeedbackError,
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
    ApprovalTargetChangedError,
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
from myntos.domain.mottak.errors import (
    InboundEmailRateLimitedError,
    InboxNotAvailableError,
    InvalidAllowedSenderError,
    InvalidInboundEmailError,
    InvalidWebhookSignatureError,
    MailDocumentAlreadyBookedError,
    MailDocumentDismissedError,
    MailDocumentInSpamError,
    MailDocumentInvalidError,
    MailDocumentNotFoundError,
)
from myntos.domain.notifications.errors import (
    InvalidPushDeviceError,
    PushCompanyNotFoundError,
    PushDeviceRateLimitedError,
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
    PeppolNotAvailableError,
    ReceivingAlreadyClaimedError,
    ReceivingConflictError,
    RecipientNotOnPeppolError,
    SendUncertainError,
    TransmissionNotFoundError,
    TransmissionNotUncertainError,
)
from myntos.domain.server_errors.errors import ServerErrorNotFoundError
from myntos.domain.skatt.krav import InvalidKravPeriodError
from myntos.domain.status.errors import (
    InvalidStatusIncidentError,
    StatusIncidentNotFoundError,
)
from myntos.domain.webhooks.errors import (
    InvalidWebhookDataError,
    InvalidWebhookEventsError,
    InvalidWebhookUrlError,
    WebhookNotAvailableError,
    WebhookNotFoundError,
)
from myntos.integrations.brreg import (
    RegisterUnavailableError,
    UnitDeletedError,
    UnitNotFoundError,
)

PLATFORM_STATUS_BY_ERROR: dict[type[Exception], int] = {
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
    DocumentEmailRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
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
    TransmissionNotUncertainError: status.HTTP_409_CONFLICT,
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
    ApprovalTargetChangedError: status.HTTP_409_CONFLICT,
    NotYourAgentError: status.HTTP_403_FORBIDDEN,
    ApprovalTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    TooManyPendingApprovalsError: status.HTTP_429_TOO_MANY_REQUESTS,
    AttachmentsNotAcceptedError: status.HTTP_409_CONFLICT,
    FilingIsDoneOnThePageError: status.HTTP_409_CONFLICT,
    IdPortenLoginRequiredError: status.HTTP_409_CONFLICT,
    AlreadyFiledError: status.HTTP_409_CONFLICT,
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
    MailDocumentInSpamError: status.HTTP_409_CONFLICT,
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
    DialogportenRemoteError: status.HTTP_502_BAD_GATEWAY,
    InvalidKravPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ClientDelegationsScopeMissingError: status.HTTP_502_BAD_GATEWAY,
    # --- Utgående webhooks ---
    WebhookNotFoundError: status.HTTP_404_NOT_FOUND,
    WebhookNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    InvalidWebhookUrlError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWebhookEventsError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWebhookDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Mobilvarsler (push) ---
    PushCompanyNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidPushDeviceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PushDeviceRateLimitedError: status.HTTP_429_TOO_MANY_REQUESTS,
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
