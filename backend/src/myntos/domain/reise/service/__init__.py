"""Business logic for travel claims (reiseregning), employee outlays (utlegg), and ENK kjørebok.

All writes follow the same transaction boundary as the rest of Myntos: nothing
here commits, so creating, booking, paying out, or reversing a claim with its
vouchers and explanations succeeds atomically or rolls back cleanly.

**Accounting model:**
- AS / employer ``reiseregning`` and ``utlegg`` book onto ``7100`` (mileage),
  ``7150`` (diett and nattillegg), and ``7140``/``7160`` (receipt outlays, with
  net + ``2710`` input VAT split when VAT-registered and a deductible input VAT
  code is selected), crediting ``2910 Gjeld til ansatte``. Payout debits
  ``2910`` and credits ``1920 Bankinnskudd`` (or ``1900 Kontanter``).
- ENK ``kjorebok`` enforces the statutory ``< 6 000 km/year`` cumulative cap
  per vehicle (at ``>= 6 000 km`` the car becomes a yrkesbil taxed on actual
  operating costs instead of the flat ``3.50 kr/km`` deduction) and books
  VAT-free Debit ``7080 Bruk av privat bil i næring (ENK)`` / Credit ``2060
  Privatkonto``.
- All vouchers land in the dedicated ``REISE`` journal and are reversed only
  through :func:`reverse_claim` with a written reason (bokføringsforskriften
  § 5-12), keeping claim status and ledger history strictly in sync.
"""

from __future__ import annotations

from ._common import (
    _RATE_QUANT,
    ALLOWED_OUTLAY_TAX_CODES,
    MAX_CLAIMANT_NAME,
    MAX_DESCRIPTION,
    MAX_DESTINATION,
    MAX_EXPLANATION,
    MAX_PLACE,
    MAX_PURPOSE,
    MAX_TITLE,
    MAX_VEHICLE_REG,
    MIN_EXPLANATION,
    AppendTripInput,
    AutopassImportResult,
    ClaimAttachmentView,
    ClaimInput,
    ClaimItemInput,
    ClaimItemView,
    ClaimUpdateInput,
    ClaimView,
    KjorebokStatusView,
    VehicleKmStatus,
    _check_positive_money,
    _clean_text,
    _company_accounts,
    is_enk,
    normalise_vehicle_reg,
)
from .drafts import (
    _resolve_employee_id,
    append_kjoring_trip,
    create_claim,
    delete_claim,
    import_autopass_csv,
    update_claim,
)
from .posting import (
    _resolve_tax_code,
    approve_claim,
    attach_receipt,
    book_claim,
    payout_claim,
    reverse_claim,
)
from .queries import (
    get_claim,
    get_claim_row,
    hydrate_claims,
    kjorebok_status,
    list_claims,
)

__all__ = [
    "ALLOWED_OUTLAY_TAX_CODES",
    "MAX_CLAIMANT_NAME",
    "MAX_DESCRIPTION",
    "MAX_DESTINATION",
    "MAX_EXPLANATION",
    "MAX_PLACE",
    "MAX_PURPOSE",
    "MAX_TITLE",
    "MAX_VEHICLE_REG",
    "MIN_EXPLANATION",
    "_RATE_QUANT",
    "AppendTripInput",
    "AutopassImportResult",
    "ClaimAttachmentView",
    "ClaimInput",
    "ClaimItemInput",
    "ClaimItemView",
    "ClaimUpdateInput",
    "ClaimView",
    "KjorebokStatusView",
    "VehicleKmStatus",
    "_check_positive_money",
    "_clean_text",
    "_company_accounts",
    "_resolve_employee_id",
    "_resolve_tax_code",
    "append_kjoring_trip",
    "approve_claim",
    "attach_receipt",
    "book_claim",
    "create_claim",
    "delete_claim",
    "get_claim",
    "get_claim_row",
    "hydrate_claims",
    "import_autopass_csv",
    "is_enk",
    "kjorebok_status",
    "list_claims",
    "normalise_vehicle_reg",
    "payout_claim",
    "reverse_claim",
    "update_claim",
]
