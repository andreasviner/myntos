"""Domain errors for inventory, purchasing, and logistics (lager og logistikk).

Subclasses the registered product error hierarchy so :func:`myntos.api.errors.status_for`
deterministically maps every refusal to HTTP 404, 409, or 422 with a stable
snake_case machine code.
"""

from myntos.domain.produkter.errors import (
    DuplicateProductError,
    InvalidProductError,
    ProductNotFoundError,
)


class WarehouseNotFoundError(ProductNotFoundError):
    """No warehouse with this id belongs to the company."""


class PurchaseOrderNotFoundError(ProductNotFoundError):
    """No purchase order with this id belongs to the company."""


class DuplicateWarehouseError(DuplicateProductError):
    """The company already has a warehouse with this code."""


class WarehouseInUseError(DuplicateProductError):
    """The warehouse cannot be deleted because it holds movements or purchase orders."""


class PurchaseOrderStateError(DuplicateProductError):
    """The purchase order is not in a status that permits this action."""


class InsufficientStockError(DuplicateProductError):
    """The warehouse does not hold enough stock to complete the transfer or issue."""


class StocktakeReconciliationConfirmationRequiredError(DuplicateProductError):
    """Ledger reconciliation on 1460 differs from counted variance and requires confirmation."""


class InvalidLagerDataError(InvalidProductError):
    """Input validation failed for a warehouse, stock setting, movement, PO, or stocktake."""
