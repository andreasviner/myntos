"""Wave 11 regression tests for shared XML helpers, EN Altinn error parity, and prepayment offset.

Covers `#325` (`#324` items #34, #35, #43):
- Item 1 (`#324` #43): Shared ``myntos.core.xml_safe`` helpers
  (``append_subelement``, ``find_child``, ``find_children``, ``child_text``).
- Item 2 (`#324` #34): Exact and parameterized EN localization parity for the 3
  Wave 10 Altinn error strings (``aarsregnskap/helpers.py:609``,
  ``aksjonaer/filing.py:324-328``, ``skattemelding/submission.py:242``) with
  zero ``report_untranslated_text`` alerts.
- Item 3 (`#324` #35): ``snap_supplier_avregn_body`` reads ``applied_amount``
  for credit-note offsets and falls back to ``amount`` for prepayment offsets.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any
from unittest.mock import MagicMock

import pytest

from myntos.auth._approval_fingerprints_ops_settlement import snap_supplier_avregn_body
from myntos.core import error_messages_en
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.core.xml_safe import (
    append_subelement,
    child_text,
    find_child,
    find_children,
)
from myntos.domain.ledger.models import Company


def test_wave11_xml_safe_shared_helpers() -> None:
    """#324 #43: append_subelement, find_child, find_children, child_text behave identically."""
    root = ET.Element("{urn:test:ns}Root")
    empty = append_subelement(root, "{urn:test:ns}Empty")
    assert empty.text is None

    dirty = append_subelement(root, "{urn:test:ns}Item", "  ok\x00\x0bval\x1f  ")
    assert dirty.text == "  okval  "
    append_subelement(root, "{urn:test:ns}Item", "second")
    nested_parent = append_subelement(root, "{urn:test:ns}Wrapper")
    append_subelement(nested_parent, "{urn:test:ns}Item", "grandchild")
    append_subelement(root, "Plain", "   ")

    first = find_child(root, "Item")
    assert first is dirty
    assert find_child(root, "Missing") is None

    # Direct children only (grandchild inside Wrapper is excluded).
    items = find_children(root, "Item")
    assert [el.text for el in items] == ["  okval  ", "second"]
    assert find_children(root, "Missing") == []

    assert child_text(root, "Item") == "okval"
    assert child_text(root, "Empty") is None
    assert child_text(root, "Plain") is None
    assert child_text(root, "Missing") is None
    assert child_text(None, "Item") is None


def test_wave11_en_altinn_error_messages_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """#324 #34: All 3 Wave 10 Altinn NB strings translate cleanly without untranslated alerts."""
    untranslated_calls: list[tuple[str, str, str | None]] = []

    def _spy(text: str, *, source: str, code: str | None = None) -> None:
        untranslated_calls.append((text, source, code))

    monkeypatch.setattr(error_messages_en, "report_untranslated_text", _spy)

    # 1. Parameterized aarsregnskap uncertain-sign error (including nested parens / newline).
    aars_nb = (
        "Svaret fra Altinn gikk tapt under signering. Årsregnskapet kan likevel være signert og "
        "innsendt i Altinn. Oppdater status eller kontroller Altinn før du eventuelt forsøker å "
        "signere på nytt. (ReadTimeout (504)\nretry)"
    )
    aars_en = error_messages_en.localize_text(aars_nb, language="en")
    assert aars_en == (
        "The response from Altinn was lost during signing. The annual accounts may still have "
        "been signed and submitted in Altinn. Refresh status or check Altinn before attempting "
        "to sign again. (ReadTimeout (504)\nretry)"
    )
    assert not looks_like_untranslated_norwegian(aars_en)

    # 2. Parameterized aksjonaer aborted-connection error.
    aksj_nb = (
        "Tilkoblingen mot Skatteetaten ble avbrutt etter innsending. "
        "Oppgaven kan likevel være mottatt. Kontroller status i Altinn før du "
        "sender på nytt (CancelledError)."
    )
    aksj_en = error_messages_en.localize_text(aksj_nb, language="en")
    assert aksj_en == (
        "The connection to Skatteetaten was interrupted after submission. "
        "The return may still have been received. Check status in Altinn before "
        "submitting again (CancelledError)."
    )
    assert not looks_like_untranslated_norwegian(aksj_en)

    # 3. Exact skattemelding duplicate Altinn-instance error (must beat BY_CODE generic fallback).
    skatt_nb = (
        "denne skattemeldingen har allerede en Altinn-instans; kontroller status i Altinn og "
        "kontroller meldingen på nytt hvis den ikke ble sendt"
    )
    skatt_en = error_messages_en.translate_error_detail(
        "skattemelding_not_submittable", skatt_nb, language="en"
    )
    assert skatt_en == (
        "This tax return already has an Altinn instance; check its status in Altinn and "
        "revalidate the return if it was not submitted."
    )
    assert not looks_like_untranslated_norwegian(skatt_en)

    for text in (aars_nb, aars_en, aksj_nb, aksj_en, skatt_nb, skatt_en):
        assert "\u2014" not in text
    assert untranslated_calls == []


@pytest.mark.asyncio
async def test_wave11_prepayment_offset_reads_amount_field() -> None:
    """#324 #35: snap_supplier_avregn_body handles both applied_amount and amount."""
    dummy_db = MagicMock()
    dummy_company = MagicMock(spec=Company)

    async def _fake_snap_inv(_db: Any, _company: Company, _path: str, pk: int) -> dict[str, Any]:
        return {"kind": "supplier_invoice", "id": pk}

    def _coerce(val: Any) -> int | None:
        return val if isinstance(val, int) and val > 0 else None

    # Credit-note payload uses applied_amount -> auto_amount=False.
    cn_snap = await snap_supplier_avregn_body(
        dummy_db,
        dummy_company,
        "/companies/1/leverandorfakturaer/10/avregn",
        {"supplier_invoice_id": 7, "applied_amount": "250.00", "applied_date": "2025-06-10"},
        snap_supplier_invoice=_fake_snap_inv,
        coerce_positive_int=_coerce,
        is_handled_error=lambda _e: False,
    )
    assert cn_snap[0]["auto_amount"] is False
    assert cn_snap[0]["auto_date"] is False

    # Prepayment payload uses amount -> auto_amount=False.
    prep_snap = await snap_supplier_avregn_body(
        dummy_db,
        dummy_company,
        "/companies/1/leverandorfaktura/forskudd/10/avregn",
        {"supplier_invoice_id": 7, "amount": "250.00", "applied_date": "2025-06-10"},
        snap_supplier_invoice=_fake_snap_inv,
        coerce_positive_int=_coerce,
        is_handled_error=lambda _e: False,
    )
    assert prep_snap[0]["auto_amount"] is False
    assert prep_snap[0]["target_invoice"] == {"kind": "supplier_invoice", "id": 7}

    # Prepayment payload with omitted/blank amount -> auto_amount=True.
    prep_blank = await snap_supplier_avregn_body(
        dummy_db,
        dummy_company,
        "/companies/1/leverandorfaktura/forskudd/10/avregn",
        {"supplier_invoice_id": 7, "amount": "   ", "applied_date": "2025-06-10"},
        snap_supplier_invoice=_fake_snap_inv,
        coerce_positive_int=_coerce,
        is_handled_error=lambda _e: False,
    )
    assert prep_blank[0]["auto_amount"] is True

    # Explicit applied_amount=None stays auto_amount=True even if amount key were present.
    explicit_none = await snap_supplier_avregn_body(
        dummy_db,
        dummy_company,
        "/companies/1/leverandorfakturaer/10/avregn",
        {"supplier_invoice_id": 7, "applied_amount": None, "amount": "100.00"},
        snap_supplier_invoice=_fake_snap_inv,
        coerce_positive_int=_coerce,
        is_handled_error=lambda _e: False,
    )
    assert explicit_none[0]["auto_amount"] is True
    assert explicit_none[0]["auto_date"] is True
    assert "as_of_date" in explicit_none[0]
