"""Domain errors for extended tax, customs, liquidation, fishery and migration features.

Every error subclasses :class:`~myntos.domain.ledger.errors.LedgerError` and a
mapped status parent so :func:`myntos.api.errors.domain_error_handler` renders
the exact HTTP status code (404 / 409 / 422) and machine-readable snake_case
``code`` derived from the concrete class name.
"""

from __future__ import annotations

from myntos.domain.altinn.errors import DialogportenRemoteError
from myntos.domain.anlegg.errors import FixedAssetNotFoundError
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    InvalidAmountError,
    LedgerError,
    VoucherNotFoundError,
)


class SkattEkstraError(LedgerError):
    """Base error for extended tax, customs, liquidation, fishery and migration rules."""


class CustomsDeclarationNotFoundError(SkattEkstraError, VoucherNotFoundError):
    """No such customs declaration in this company."""


class DuplicateCustomsDeclarationError(SkattEkstraError, AlreadyReversedError):
    """A customs declaration with this declaration number already exists in this company."""


class CustomsDeclarationStateError(SkattEkstraError, AlreadyReversedError):
    """The customs declaration cannot be booked, changed or reversed in its current status."""


class CustomsBasisUnclearError(SkattEkstraError, AlreadyReversedError):
    """The VAT basis is unknown until someone says how much of a mixed amount is duty."""


class InvalidCustomsDeclarationError(SkattEkstraError, InvalidAmountError):
    """Customs declaration data or Tolletaten XML/CSV input is invalid."""


class CustomsSupplierRequiredError(SkattEkstraError, InvalidAmountError):
    """Duty or freight was to be booked on the supplier ledger without saying who is owed."""


class CustomsAltinnRemoteError(SkattEkstraError, DialogportenRemoteError):
    """Altinn 3 Correspondence API or Maskinporten could not complete the Tolletaten lookup."""


class InvalidProportionalVatError(SkattEkstraError, InvalidAmountError):
    """Proportional input VAT parameters are invalid."""


class FixedAssetScopeNotFoundError(SkattEkstraError, FixedAssetNotFoundError):
    """No such fixed asset in this company."""


class InvalidFixedAssetScopeError(SkattEkstraError, InvalidAmountError):
    """Fixed asset næring/kommune scope tag values are invalid."""


class InvalidLiquidationDataError(SkattEkstraError, InvalidAmountError):
    """AS liquidation case data or protocol type is invalid."""


class InvalidFishingSettlementError(SkattEkstraError, InvalidAmountError):
    """Fishing settlement input or deductions are invalid."""


class InvalidLineQuantityError(SkattEkstraError, InvalidAmountError):
    """Voucher line quantity or unit is invalid."""


class InvalidMigrationDataError(SkattEkstraError, InvalidAmountError):
    """Migration CSV, ZIP archive, or invoice start number input is invalid."""


class InvoiceStartNumberConflictError(SkattEkstraError, AlreadyReversedError):
    """Requested invoice start number would go backwards past issued invoices or current series."""
