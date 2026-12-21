"""Modular English translations for pre-flight accounting findings and warnings.

Merged into :mod:`myntos.core.error_messages_en` so every statutory filing,
year-end closing, opening balance, accrual, fixed-asset, manual-voucher, and
SAF-T finding renders cleanly in English when requested.
"""

from __future__ import annotations

import re

from myntos.core.findings_en import (
    aarsregnskap,
    accounting_checks,
    arsoppgjor,
    saft_errors,
    saft_export,
    saft_import,
    skattemelding,
)

_MODULES = (
    aarsregnskap,
    arsoppgjor,
    skattemelding,
    accounting_checks,
    saft_export,
    saft_import,
    saft_errors,
)

FINDINGS_EXACT_EN: dict[str, str] = {}
for _mod in _MODULES:
    FINDINGS_EXACT_EN.update(_mod.EXACT_EN)

FINDINGS_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    pair for _mod in _MODULES for pair in _mod.PATTERNS_EN
)

__all__ = ["FINDINGS_EXACT_EN", "FINDINGS_PATTERNS_EN"]
