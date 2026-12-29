"""Refusals from bank import and reconciliation.

Subclasses of :class:`~myntos.domain.ledger.errors.LedgerError`, for the reason
the bilag archive's are: one hierarchy is one status table in
:mod:`myntos.api.errors`, and a refused statement is an accounting-core refusal.
Messages are Norwegian because the bookkeeper is the one who acts on them.
"""

from myntos.domain.ledger.errors import LedgerError


class BankStatementError(LedgerError):
    """Base class for everything the bank import refuses."""


class InvalidBankStatementError(BankStatementError):
    """The file is not a camt.053 statement we can read.

    Covers malformed XML, a document type that is not camt.053, a DTD (which a
    bank statement never carries and an attack always does), and a statement
    missing the fields the import cannot do without.
    """


class UnbalancedBankStatementError(BankStatementError):
    """The statement's own arithmetic does not hold.

    Opening balance plus the booked entries must equal the closing balance. A
    file that disagrees with itself is truncated, edited or mis-exported, and
    importing the lines it does contain would reconcile the register against an
    account that never looked like that.
    """


class UnsupportedStatementCurrencyError(BankStatementError):
    """An entry or account uses an unsupported currency, mixes currencies, or lacks an FX rate.

    The ledger is carried in NOK; supported foreign-currency statements are
    converted to NOK via Norges Bank or caller-supplied rates while keeping
    each statement single-currency. Unsupported or mixed currencies are refused
    whole rather than skipped, because a statement imported without its
    currency lines no longer adds up.
    """


class UnknownStatementAccountError(BankStatementError):
    """The statement is for an account the company has not registered.

    Refused rather than added on the fly. Which accounts belong to a company is
    a statement about the company, edited on /organisasjon/ with
    ``organization:manage``, and a file somebody uploads is not evidence that
    an account is theirs: the wrong client's statement is exactly the file that
    would arrive here by mistake.
    """


class BankStatementConflictError(BankStatementError):
    """A bank reference we already hold arrives with different contents.

    The bank's reference is the dedup key, so the same reference is the same
    booking. One that now says another amount or date is either a bank
    correcting history or two different files being mixed up, and neither is
    something to resolve by keeping whichever arrived first without saying so.
    """


class BankStatementNotFoundError(BankStatementError):
    """No such statement on this company. Same answer for one next door."""


class BankLineNotFoundError(BankStatementError):
    """No such bank line on this company. Same answer for one next door."""


class BankLineAlreadyMatchedError(BankStatementError):
    """The bank line is already reconciled against a voucher."""


class VoucherAlreadyMatchedError(BankStatementError):
    """The voucher is already reconciled against another bank line.

    One movement on the account is one voucher. Two bank lines on the same
    voucher would let a single booking explain two movements of money, and the
    register would look reconciled while the account held twice the difference.
    """


class BankMatchMismatchError(BankStatementError):
    """The voucher cannot be the booking of this bank line.

    It moves a different amount, goes the other way, never touched the bank
    account, or has been reversed. Confirming it anyway would mark the line
    reconciled against an entry that does not explain it.
    """


class BankRuleNotFoundError(BankStatementError):
    """No such bank rule on this company. Same answer for one next door."""


class DuplicateBankRuleError(BankStatementError):
    """A bank rule with the same matching criteria already exists on this company."""


class InvalidBankRuleError(BankStatementError):
    """The bank rule definition is invalid or inconsistent.

    Refuses empty match criteria, negative or inverted amount bounds, and a
    rule direction that contradicts the chosen cash-flow category.
    """


class BankRuleNotMatchedError(BankStatementError):
    """No active bank rule matches this bank line, or the named rule does not apply."""


class OcrImportNotFoundError(BankStatementNotFoundError):
    """No such OCR or camt.054 import file on this company. Same answer for one next door."""


class InvalidOcrFileError(InvalidBankStatementError):
    """The uploaded file is not a valid Nets OCR Giro or ISO 20022 camt.054 payment file."""


class OcrAlreadySettledError(BankStatementConflictError):
    """Every matchable payment in this OCR import has already been settled."""


class PaymentBatchNotFoundError(BankStatementNotFoundError):
    """No such payment batch (remitteringsbunt) on this company. Same answer for one next door."""


class InvalidPaymentBatchError(InvalidBankStatementError):
    """The payment batch request is empty, invalid, or references non-payable items."""


class PaymentBatchStateError(BankStatementConflictError):
    """The payment batch cannot perform this action in its current status."""


class SelfApprovalForbiddenError(BankStatementConflictError):
    """Two-person approval requires a different user than the one who created the batch."""


class InvalidPain002Error(InvalidBankStatementError):
    """The uploaded pain.002 status report is malformed or targets another payment batch."""


class InvalidOpenBankingRequestError(InvalidBankStatementError):
    """The Open Banking provider, redirect URL, bank, or payment input is invalid."""


class OpenBankingOcrNotSupportedError(InvalidOpenBankingRequestError):
    """The recipient bank rejected KID/OCR (missing OCR agreement or invalid KID)."""


class OpenBankingNotConfiguredError(BankStatementError):
    """The selected Open Banking / PSD2 provider does not have credentials configured in .env."""


class OpenBankingRemoteError(BankStatementError):
    """The configured Open Banking / PSD2 provider could not be reached or returned invalid data."""


class OpenBankingNotFoundError(BankStatementNotFoundError):
    """No such Open Banking onboarding, consent, account, or payment on this company."""


class OpenBankingPlanRequiredError(BankStatementError):
    """Live PSD2 Open Banking requires a paid subscription tier in production."""


class OpenBankingFeeAgreementRequiredError(BankStatementError):
    """Outgoing live PSD2 payments require an explicit accepted fee billing agreement."""


class OpenBankingOnboardingRequiredError(BankStatementConflictError):
    """The company must complete ZTL onboarding (status Accepted) before this bank action."""


class OpenBankingConsentRequiredError(BankStatementConflictError):
    """An active (VALID) bank consent is required before accessing accounts or paying."""


class OpenBankingConflictError(BankStatementConflictError):
    """The Open Banking resource is in a state that conflicts with the requested operation."""


class OpenBankingRateLimitedError(BankStatementError):
    """The bank refused an unattended PSD2 request after reaching its daily access limit."""
