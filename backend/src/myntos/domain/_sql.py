"""Shared SQL query helpers for domain services."""

from __future__ import annotations


def escape_like(term: str) -> str:
    """Escape SQL ``LIKE`` / ``ILIKE`` wildcards (``\\``, ``%``, ``_``) for ``escape='\\\\'``."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def ilike_pattern(term: str) -> str:
    """Wrap an escaped search term in ``%...%`` for ``col.ilike(pattern, escape='\\\\')``."""
    return f"%{escape_like(term)}%"
