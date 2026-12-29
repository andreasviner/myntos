"""Normalization, schemas, and persistence helpers for internal booking context.

Shared by cash-flow routes, invoicing routes, and optional AI plugins so every
entry path records provenance cleanly (strictly separating human-written notes,
human prompt text, AI-written notes, user choices, and field-level manual edits)
without ever blocking a legitimate bookkeeping request on overly strict text
lengths.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag.context_models import (
    ChoiceKind,
    EntryContextSource,
    SalesDocumentContext,
    VoucherContext,
)
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.ledger.models import Company, Transaction

MAX_INTERNAL_NOTE_CHARS = 2_000
MAX_USER_PROMPT_CHARS = 2_000
MAX_KI_NOTE_CHARS = 2_000
MAX_CHOICES = 24
MAX_CHOICE_KEY_CHARS = 64
MAX_CHOICE_ACTION_CHARS = 64
MAX_CHOICE_QUESTION_CHARS = 300
MAX_CHOICE_ANSWER_CHARS = 400
MAX_EDITED_FIELDS = 30
MAX_FIELD_NAME_CHARS = 64
MAX_OVERRIDE_VALUE_CHARS = 255
MAX_KI_MODEL_CHARS = 80

_ALLOWED_SOURCES: frozenset[str] = frozenset(item.value for item in EntryContextSource)
_ALLOWED_CHOICE_KINDS: frozenset[str] = frozenset(item.value for item in ChoiceKind)
_ALLOWED_KI_LEVELS: frozenset[str] = frozenset({"free", "medium", "thinking", "ultra"})


class EntryContextChoice(BaseModel):
    """One question or confirmation choice recorded while creating an entry."""

    model_config = ConfigDict(extra="ignore")

    key: str = Field(min_length=1, max_length=128)
    question: str = Field(default="", max_length=600)
    answer: str | None = Field(default=None, max_length=800)
    action: str | None = Field(default=None, max_length=128)
    kind: ChoiceKind = ChoiceKind.OPTION


class FieldOverrideInput(BaseModel):
    """Field-level diff where the final saved value differed from KI's proposal."""

    model_config = ConfigDict(extra="ignore")

    proposed: str | None = Field(default=None, max_length=500)
    chosen: str | None = Field(default=None, max_length=500)


class EntryContextInput(BaseModel):
    """Structured internal provenance supplied alongside a voucher or invoice save."""

    model_config = ConfigDict(extra="ignore")

    entry_source: EntryContextSource = EntryContextSource.MANUAL
    ki_level: str | None = Field(default=None, max_length=32)
    ki_model: str | None = Field(default=None, max_length=128)
    ki_model_revision: str | None = Field(default=None, max_length=128)
    human_note: str | None = Field(default=None, max_length=4_000)
    user_prompt: str | None = Field(default=None, max_length=4_000)
    ki_note: str | None = Field(default=None, max_length=4_000)
    choices: list[EntryContextChoice] = Field(default_factory=list, max_length=48)
    was_manually_edited: bool = False
    edited_fields: list[str] = Field(default_factory=list, max_length=60)
    ki_overrides: dict[str, FieldOverrideInput] = Field(default_factory=dict, max_length=60)


def _clean_text(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return None
    return cleaned[:limit].rstrip() or None


def _clean_single_line(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.replace("\x00", "").split()).strip()
    if not cleaned:
        return None
    return cleaned[:limit].rstrip() or None


def _clean_source(value: EntryContextSource | str | None) -> str:
    raw = value.value if isinstance(value, EntryContextSource) else str(value or "").strip().lower()
    return raw if raw in _ALLOWED_SOURCES else EntryContextSource.MANUAL.value


def _clean_ki_level(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _ALLOWED_KI_LEVELS else None


def _clean_choices(choices: list[EntryContextChoice]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in choices[:MAX_CHOICES]:
        key = _clean_single_line(item.key, MAX_CHOICE_KEY_CHARS)
        if not key:
            continue
        kind = (
            item.kind.value
            if isinstance(item.kind, ChoiceKind)
            else str(item.kind or ChoiceKind.OPTION.value).strip().lower()
        )
        if kind not in _ALLOWED_CHOICE_KINDS:
            kind = ChoiceKind.OPTION.value
        entry: dict[str, Any] = {
            "key": key,
            "kind": kind,
        }
        question = _clean_single_line(item.question, MAX_CHOICE_QUESTION_CHARS)
        if question:
            entry["question"] = question
        answer = _clean_single_line(item.answer, MAX_CHOICE_ANSWER_CHARS)
        if answer is not None:
            entry["answer"] = answer
        action = _clean_single_line(item.action, MAX_CHOICE_ACTION_CHARS)
        if action:
            entry["action"] = action
        cleaned.append(entry)
    return cleaned


def _clean_edited_fields(fields: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in fields:
        name = _clean_single_line(raw, MAX_FIELD_NAME_CHARS)
        if name and name not in seen:
            seen.add(name)
            result.append(name)
            if len(result) >= MAX_EDITED_FIELDS:
                break
    return result


def _clean_overrides(
    overrides: dict[str, FieldOverrideInput],
) -> dict[str, dict[str, str | None]]:
    cleaned: dict[str, dict[str, str | None]] = {}
    for raw_key, diff in overrides.items():
        if len(cleaned) >= MAX_EDITED_FIELDS:
            break
        key = _clean_single_line(raw_key, MAX_FIELD_NAME_CHARS)
        if not key:
            continue
        proposed = _clean_single_line(diff.proposed, MAX_OVERRIDE_VALUE_CHARS)
        chosen = _clean_single_line(diff.chosen, MAX_OVERRIDE_VALUE_CHARS)
        if proposed == chosen:
            continue
        cleaned[key] = {"proposed": proposed, "chosen": chosen}
    return cleaned


def _normalize_payload(
    *,
    context_input: EntryContextInput | None,
    internal_note: str | None,
) -> dict[str, Any] | None:
    """Normalize and merge top-level ``internal_note`` with ``EntryContextInput``.

    Returns ``None`` when there is nothing meaningful to store (a plain manual
    entry with no internal note, no prompt, no KI note, no choices, and no
    overrides), avoiding empty rows on routine manual bookings.
    """
    explicit_note = _clean_text(internal_note, MAX_INTERNAL_NOTE_CHARS)
    ctx_human_note = (
        _clean_text(context_input.human_note, MAX_INTERNAL_NOTE_CHARS)
        if context_input is not None
        else None
    )
    human_note = explicit_note if explicit_note is not None else ctx_human_note
    user_prompt = (
        _clean_text(context_input.user_prompt, MAX_USER_PROMPT_CHARS)
        if context_input is not None
        else None
    )
    ki_note = (
        _clean_text(context_input.ki_note, MAX_KI_NOTE_CHARS) if context_input is not None else None
    )
    choices = _clean_choices(context_input.choices) if context_input is not None else []
    edited_fields = (
        _clean_edited_fields(context_input.edited_fields) if context_input is not None else []
    )
    ki_overrides = _clean_overrides(context_input.ki_overrides) if context_input is not None else {}
    for field_name in ki_overrides:
        if field_name not in edited_fields and len(edited_fields) < MAX_EDITED_FIELDS:
            edited_fields.append(field_name)
    was_manually_edited = bool(
        (context_input.was_manually_edited if context_input is not None else False)
        or edited_fields
        or ki_overrides
    )
    entry_source = _clean_source(context_input.entry_source if context_input is not None else None)
    ki_level = _clean_ki_level(context_input.ki_level if context_input is not None else None)
    ki_model = (
        _clean_single_line(context_input.ki_model, MAX_KI_MODEL_CHARS)
        if context_input is not None
        else None
    )
    ki_model_revision = (
        _clean_single_line(context_input.ki_model_revision, MAX_KI_MODEL_CHARS)
        if context_input is not None
        else None
    )

    has_signal = any(
        (
            human_note is not None,
            user_prompt is not None,
            ki_note is not None,
            bool(choices),
            was_manually_edited,
            ki_level is not None,
            ki_model is not None,
            entry_source != EntryContextSource.MANUAL.value,
        )
    )
    if not has_signal:
        return None
    return {
        "entry_source": entry_source,
        "ki_level": ki_level,
        "ki_model": ki_model,
        "ki_model_revision": ki_model_revision,
        "human_note": human_note,
        "user_prompt": user_prompt,
        "ki_note": ki_note,
        "choices_json": choices,
        "was_manually_edited": was_manually_edited,
        "edited_fields_json": edited_fields,
        "ki_overrides_json": ki_overrides,
    }


async def save_voucher_context(
    db: AsyncSession,
    *,
    company: Company,
    transaction: Transaction,
    context_input: EntryContextInput | None = None,
    internal_note: str | None = None,
) -> VoucherContext | None:
    """Persist append-only internal context alongside a newly posted voucher."""
    normalized = _normalize_payload(context_input=context_input, internal_note=internal_note)
    if normalized is None:
        return None
    row = VoucherContext(
        company_id=company.id,
        transaction_pk=transaction.id,
        **normalized,
    )
    db.add(row)
    await db.flush()
    return row


async def upsert_sales_document_context(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    context_input: EntryContextInput | None = None,
    internal_note: str | None = None,
    internal_note_sent: bool = False,
) -> SalesDocumentContext | None:
    """Create or update internal context for a draft invoice (never mutates issued invoices)."""
    if document.status is not InvoiceStatus.UTKAST:
        return None
    existing = await db.scalar(
        select(SalesDocumentContext).where(
            SalesDocumentContext.company_id == company.id,
            SalesDocumentContext.sales_document_id == document.id,
        )
    )
    cleaned_explicit = (
        _clean_text(internal_note, MAX_INTERNAL_NOTE_CHARS) if internal_note_sent else None
    )
    if existing is None:
        normalized = _normalize_payload(
            context_input=context_input,
            internal_note=cleaned_explicit if internal_note_sent else internal_note,
        )
        if normalized is None:
            return None
        row = SalesDocumentContext(
            company_id=company.id,
            sales_document_id=document.id,
            **normalized,
        )
        db.add(row)
        await db.flush()
        return row

    if context_input is not None:
        normalized = _normalize_payload(
            context_input=context_input,
            internal_note=(
                cleaned_explicit
                if internal_note_sent
                else (context_input.human_note or existing.human_note)
            ),
        )
        if normalized is not None:
            if (
                normalized["entry_source"] != EntryContextSource.MANUAL.value
                or existing.entry_source == EntryContextSource.MANUAL.value
            ):
                existing.entry_source = normalized["entry_source"]
            existing.ki_level = normalized["ki_level"] or existing.ki_level
            existing.ki_model = normalized["ki_model"] or existing.ki_model
            existing.ki_model_revision = (
                normalized["ki_model_revision"] or existing.ki_model_revision
            )
            existing.human_note = (
                cleaned_explicit if internal_note_sent else normalized["human_note"]
            )
            existing.user_prompt = normalized["user_prompt"] or existing.user_prompt
            existing.ki_note = normalized["ki_note"] or existing.ki_note
            if normalized["choices_json"]:
                existing.choices_json = normalized["choices_json"]
            existing.was_manually_edited = bool(
                existing.was_manually_edited or normalized["was_manually_edited"]
            )
            if normalized["edited_fields_json"]:
                existing.edited_fields_json = normalized["edited_fields_json"]
            if normalized["ki_overrides_json"]:
                existing.ki_overrides_json = normalized["ki_overrides_json"]
            existing.updated_at = utc_now()
            await db.flush()
            return existing

    if internal_note_sent:
        existing.human_note = cleaned_explicit
        existing.updated_at = utc_now()
        await db.flush()
    return existing


async def voucher_internal_notes(
    db: AsyncSession, company_id: int, transaction_pks: Collection[int]
) -> dict[int, str | None]:
    """Batch-fetch explicit ``human_note`` values for vouchers (for edit prefill)."""
    if not transaction_pks:
        return {}
    rows = await db.execute(
        select(VoucherContext.transaction_pk, VoucherContext.human_note).where(
            VoucherContext.company_id == company_id,
            VoucherContext.transaction_pk.in_(transaction_pks),
            VoucherContext.human_note.is_not(None),
        )
    )
    return dict(rows.tuples().all())


async def sales_document_internal_notes(
    db: AsyncSession, company_id: int, document_pks: Collection[int]
) -> dict[int, str | None]:
    """Batch-fetch explicit ``human_note`` values for sales documents (for draft editing)."""
    if not document_pks:
        return {}
    rows = await db.execute(
        select(SalesDocumentContext.sales_document_id, SalesDocumentContext.human_note).where(
            SalesDocumentContext.company_id == company_id,
            SalesDocumentContext.sales_document_id.in_(document_pks),
            SalesDocumentContext.human_note.is_not(None),
        )
    )
    return dict(rows.tuples().all())
