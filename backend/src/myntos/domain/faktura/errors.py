"""Refusals from the invoicing domain.

Same shape as :mod:`myntos.domain.ledger.errors`: meaning here, status codes in
:mod:`myntos.api.errors`, Norwegian messages because the person who has to act
on them is the one issuing the invoice.

The split worth noticing is between :class:`InvoiceNotCompliantError` and the
rest. The others are ordinary refusals: wrong id, wrong state, bad amount. That
one carries the list of :class:`~myntos.domain.faktura.compliance.Violation` the
document failed on, because "this invoice is not legal yet" is only useful to a
user together with *which requirement* is unmet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle only exists for type checkers
    from myntos.domain.faktura.compliance import Violation


class FakturaError(Exception):
    """Base class for every refusal from the invoicing domain."""


class InvoiceNotFoundError(FakturaError):
    """No such invoice in this company.

    The same error whether it never existed or belongs to another tenant, so the
    API cannot be used to probe for ids.
    """


class EhfNotAvailableError(FakturaError):
    """The document has no e-invoice, because it has not been issued.

    Distinct from :class:`InvoiceNotFoundError` even though both answer 404: the
    invoice exists and the caller may see it; it is the XML that does not exist
    yet, and a client that got ``invoice_not_found`` here would reasonably
    conclude the id was wrong.
    """


class InvoiceNotDraftError(FakturaError):
    """The invoice has been issued and can no longer be changed.

    Bokføringsforskriften § 5-2-7 is the reason there is no edit path: an issued
    sales document is corrected by a kreditnota that reverses it, never by
    rewriting what the customer already received.
    """


class AlreadyCreditedError(FakturaError):
    """The invoice has already been reversed by a kreditnota."""


class NotCreditableError(FakturaError):
    """Only an issued faktura can be credited, not a draft, not a kreditnota."""


class InvoiceNotCompliantError(FakturaError):
    """The document does not meet bokføringsforskriften § 5-1.

    Raised on issue, never on save: a draft is allowed to be incomplete while it
    is being written. The checks run at the one moment the answer becomes
    binding.
    """

    def __init__(self, violations: list[Violation]) -> None:
        self.violations = violations
        summary = "; ".join(v.message for v in violations)
        super().__init__(f"fakturaen mangler noe loven krever: {summary}")


class InvalidLineError(FakturaError):
    """A line's quantity, price or discount is not a usable number."""


class NotACustomerError(FakturaError):
    """The party on an invoice must be registered as a kunde, not a leverandør."""


class UnsupportedCurrencyError(FakturaError):
    """The currency code is not a supported three-letter ISO 4217 currency."""


class InvalidExchangeRateError(FakturaError):
    """The supplied exchange rate is missing, non-positive, or has too many decimals."""


class ExchangeRateUnavailableError(FakturaError):
    """Norges Bank did not return an exchange rate for the requested currency and date."""


class NotRefundableError(FakturaError):
    """Only an issued credit note can have a bank or cash refund booked against it."""


class RefundExceedsCreditNoteError(FakturaError):
    """The requested refund exceeds what remains unrefunded on the credit note."""


class NotPayableError(FakturaError):
    """A payment can only be registered on an issued faktura that is not credited.

    A draft owes nothing yet, a kreditnota is money the seller owes rather than
    is owed, and a credited invoice has been cancelled: the customer owes
    nothing on it, whatever they paid before it was credited.
    """


class PaymentExceedsOutstandingError(FakturaError):
    """The payment is more than what is still owed on the invoice.

    Refused rather than booked, because the excess is not a payment of this
    invoice: it is money the company owes the customer back, or a payment of
    another invoice, and which one is the person's to say. Registering the
    whole amount here would mark the invoice overpaid and leave 1500 for the
    customer in credit with nothing saying why.
    """


class PaymentInFutureError(FakturaError):
    """The payment is dated after today.

    A payment is registered when the money has come, from the bank statement
    that says so. One dated ahead is a payment nobody has seen yet, which is
    exactly what marking an invoice paid on its due date would book.
    """


class PaymentNotFoundError(FakturaError):
    """No such payment voucher on this invoice in this company.

    Same 404 answer whether the voucher never existed, belongs to another
    invoice, or belongs to another company, so ids cannot be probed.
    """


class ReminderNotFoundError(FakturaError):
    """No such reminder on this invoice in this company.

    Same 404 answer whether the reminder never existed, belongs to another
    invoice, or belongs to another company, so ids cannot be probed.
    """


class ReminderNotAllowedError(FakturaError):
    """This invoice cannot be reminded in its current state.

    Refuses drafts, credit notes, paid invoices, credited invoices, written-off
    invoices, and invoices whose original due date has not passed yet.
    """


class InvalidReminderError(FakturaError):
    """The reminder request violates Norwegian statutory reminder or interest rules.

    Covers fees before 14 days after due date, fees exceeding 1/20 of the
    inkassosats, more than two fee-bearing notices (inkassoforskriften § 1-3),
    payment deadlines shorter than 14 days on purring/inkassovarsel, or dates
    in the future.
    """


class InvoiceNotWritableOffError(FakturaError):
    """The invoice cannot be written off as a bad debt in its current state.

    Only an issued sales invoice with an open balance (neither draft, credit
    note, credited, paid, nor already written off) can be written off to 7830.
    """


class InvalidWriteOffError(FakturaError):
    """The bad-debt write-off parameters are invalid (for instance a future date)."""


class CreditExceedsInvoiceError(FakturaError):
    """The requested credit note exceeds what remains uncredited on the invoice."""


class InvalidDiscountError(FakturaError):
    """A line or document discount is out of range or combines percentage and fixed amount."""


class InvalidLanguageError(FakturaError):
    """The invoice language is not one of the supported values ('nb' or 'en')."""


class InvalidPdfStyleError(FakturaError):
    """The invoice PDF style is not one of the supported visual presets."""


class LogoNotFoundError(FakturaError):
    """The company has no invoice logo uploaded."""


class InvalidLogoError(FakturaError):
    """The uploaded logo is empty, too large, corrupt, or not a JPEG/PNG image."""


class RecurringInvoiceNotFoundError(FakturaError):
    """No recurring invoice template with that id exists in this company."""


class InvalidRecurringInvoiceError(FakturaError):
    """The recurring invoice template data failed validation."""


class InvalidNumberSeriesError(FakturaError):
    """The requested invoice number series configuration is invalid."""


class NumberSeriesConflictError(FakturaError):
    """Updating the invoice number series would move backwards or collide (§ 5-1-3)."""


class InvalidInvoiceDateError(FakturaError):
    """The supplied invoice date is outside the valid range or matches the existing date."""


class InvoiceDateChangeNotAllowedError(FakturaError):
    """The invoice cannot have its date changed in its current state."""
