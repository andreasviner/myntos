"""Domain errors for the products register."""

from __future__ import annotations


class ProduktError(Exception):
    """Base class for every products register refusal."""


class ProductNotFoundError(ProduktError):
    """No product with that id exists in this company."""


class DuplicateProductError(ProduktError):
    """Another product in this company already uses that product number."""


class InvalidProductError(ProduktError):
    """Product data failed validation (price, tax code, unit, or sales account)."""
