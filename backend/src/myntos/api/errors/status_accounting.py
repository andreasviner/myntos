"""HTTP status mappings for core accounting, banking, invoicing, and operations errors."""

from __future__ import annotations

from fastapi import status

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
    DuplicateBankRuleError,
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
    AttachmentAlreadyRemovedError,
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
from myntos.domain.dokumentarkiv.errors import (
    ArchiveDocumentNotFoundError,
    InvalidArchiveDocumentError,
)
from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    CreditExceedsInvoiceError,
    EhfNotAvailableError,
    ExchangeRateUnavailableError,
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
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    ConnectorEncryptionUnavailableError,
    ConnectorEventAlreadyBookedError,
    ConnectorEventNeedsReviewError,
    ConnectorEventNotFoundError,
    ConnectorLimitReachedError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
    KoblingerError,
    UnknownConnectorProviderError,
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
    CashFlowTypeNotAllowedError,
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
    InvalidRecurringSetupError,
    InvalidReportPeriodError,
    InvalidVatPeriodError,
    NotAuthorizedForPartyError,
    PartyNotFoundError,
    PeriodLockConflictError,
    PeriodLockedError,
    PeriodOutsideBooksError,
    PrimaryBankAccountRequiredError,
    PrivateAddressRequiredError,
    SegmentNotEnabledError,
    TaxCodeNotAllowedError,
    TestCompanyForbiddenError,
    TestCompanyLimitError,
    UnknownCashFlowTypeError,
    UnknownTaxCodeError,
    UnlockReasonRequiredError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.posting import TaxRateNotFoundError
from myntos.domain.leverandor.errors import (
    CreditNoteHasOffsetApplicationsError,
    CreditNoteOffsetAlreadyReversedError,
    CreditNoteOffsetExceedsRemainingError,
    CreditNoteOffsetSupplierMismatchError,
    DuplicateSupplierInvoiceError,
    InvalidCreditNoteOffsetError,
    InvalidSupplierInvoiceError,
    InvalidSupplierPrepaymentError,
    NotASupplierError,
    PrepaymentAlreadyReversedError,
    PrepaymentApplicationAlreadyReversedError,
    PrepaymentExceedsRemainingError,
    PrepaymentHasApplicationsError,
    PrepaymentSupplierMismatchError,
    SupplierCreditNoteApplicationNotFoundError,
    SupplierInvoiceAlreadyReversedError,
    SupplierInvoiceHasPaymentsError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
    SupplierPrepaymentApplicationNotFoundError,
    SupplierPrepaymentNotFoundError,
)
from myntos.domain.manuelt_bilag.errors import InvalidManualVoucherError
from myntos.domain.oppgjor.errors import (
    DuplicateSettlementError,
    InvalidOppgjorError,
    OppgjorError,
    UnbalancedZReportError,
    UnsupportedSettlementFormatError,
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
    ProductHasStockMovementsError,
    ProductNotFoundError,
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
from myntos.domain.tilbud.errors import (
    InvalidQuoteError,
    InvalidQuoteTransitionError,
    QuoteAlreadyInvoicedError,
    QuoteNotDeletableError,
    QuoteNotEditableError,
    QuoteNotFoundError,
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
)

ACCOUNTING_STATUS_BY_ERROR: dict[type[Exception], int] = {
    # --- Accounting core ---
    # Same reasoning as NotAMemberError: another organization's company is
    # indistinguishable from one that does not exist.
    CompanyNotFoundError: status.HTTP_404_NOT_FOUND,
    VoucherNotFoundError: status.HTTP_404_NOT_FOUND,
    AttachmentNotFoundError: status.HTTP_404_NOT_FOUND,
    AttachmentAlreadyRemovedError: status.HTTP_409_CONFLICT,
    ReadingNotFoundError: status.HTTP_404_NOT_FOUND,
    PartyNotFoundError: status.HTTP_404_NOT_FOUND,
    # 404 for the same reason as every other sub-resource: an account belonging
    # to the company next door is indistinguishable from one that never existed.
    BankAccountNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateCompanyError: status.HTTP_409_CONFLICT,
    TestCompanyForbiddenError: status.HTTP_409_CONFLICT,
    TestCompanyLimitError: status.HTTP_409_CONFLICT,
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
    CannotReverseHereError: status.HTTP_409_CONFLICT,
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
    CashFlowTypeNotAllowedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnknownTaxCodeError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    PeriodOutsideBooksError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: a code with no rate on the date, in a year brought over from the
    # previous program whose files never used it (ledger.service.open_earlier_years).
    TaxRateNotFoundError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedDocumentError: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    DocumentTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    ArchiveDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidArchiveDocumentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # A manual voucher's findings, answered by its routes with the list like
    # the opening balance's. Its not-found is the ledger's VoucherNotFoundError, 404.
    InvalidManualVoucherError: status.HTTP_422_UNPROCESSABLE_CONTENT,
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
    DuplicateBankRuleError: status.HTTP_409_CONFLICT,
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
    InvalidRecurringSetupError: status.HTTP_422_UNPROCESSABLE_CONTENT,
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
    ProductHasStockMovementsError: status.HTTP_409_CONFLICT,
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
    DuplicateSupplierInvoiceError: status.HTTP_409_CONFLICT,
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
    SupplierCreditNoteApplicationNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidCreditNoteOffsetError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CreditNoteOffsetSupplierMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CreditNoteOffsetExceedsRemainingError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    CreditNoteOffsetAlreadyReversedError: status.HTTP_409_CONFLICT,
    CreditNoteHasOffsetApplicationsError: status.HTTP_409_CONFLICT,
    # --- Attestering (innkjøps- og utgiftsgodkjenning) ---
    ApprovalRuleNotFoundError: status.HTTP_404_NOT_FOUND,
    ApprovalRequestNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidApprovalError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ApprovalConflictError: status.HTTP_409_CONFLICT,
    ApprovalForbiddenError: status.HTTP_403_FORBIDDEN,
    AlreadyApprovedByUserError: status.HTTP_409_CONFLICT,
    ApprovalRequiredBeforePaymentError: status.HTTP_409_CONFLICT,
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
    # --- Betalingsoppgjør og dagsoppgjør (Z-rapport) ---
    OppgjorError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidOppgjorError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    DuplicateSettlementError: status.HTTP_409_CONFLICT,
    UnsupportedSettlementFormatError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnbalancedZReportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Tredjepartstilkoblinger (nettbutikk, betaling, kassasystem) ---
    KoblingerError: status.HTTP_400_BAD_REQUEST,
    ConnectionNotFoundError: status.HTTP_404_NOT_FOUND,
    ConnectorEventNotFoundError: status.HTTP_404_NOT_FOUND,
    UnknownConnectorProviderError: status.HTTP_400_BAD_REQUEST,
    InvalidConnectorConfigError: status.HTTP_400_BAD_REQUEST,
    ConnectorAuthError: status.HTTP_400_BAD_REQUEST,
    ConnectorSyncError: status.HTTP_502_BAD_GATEWAY,
    ConnectorEventAlreadyBookedError: status.HTTP_409_CONFLICT,
    ConnectorEventNeedsReviewError: status.HTTP_400_BAD_REQUEST,
    ConnectorOAuthNotConfiguredError: status.HTTP_400_BAD_REQUEST,
    ConnectorLimitReachedError: status.HTTP_409_CONFLICT,
    ConnectorEncryptionUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}
