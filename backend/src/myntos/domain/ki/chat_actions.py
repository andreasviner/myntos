"""Actionable AI assistant proposals inside ``/ki/`` chat (#51).

The ``/ki/`` assistant can attach structured, confirm-before-creating proposals
in fenced ```` ```myntos-action ```` JSON blocks:

- ``utkast_faktura``: draft sales invoice (calls ``domain/faktura/service.create_draft``;
  **never** auto-issues or sends EHF!).
- ``utkast_tilbud``: draft quote (calls ``domain/tilbud/service.create_quote``;
  draft only!).
- ``utkast_manuelt_bilag``: preview-verified balanced manual voucher proposal
  (reviewed via ``domain/manuelt_bilag/service.review``; posted via
  ``post_voucher`` with period-lock enforcement ONLY after explicit user confirmation).
- ``utkast_kontantstrom``: proposed cash-flow payment entry (booked via
  ``domain/ledger/service.record_cash_flow`` with period-lock enforcement ONLY
  after explicit user confirmation).

Malformed LLM output inside a ``myntos-action`` fence is always stripped and
discarded cleanly so chat never crashes or leaks raw JSON. Every persisted
proposal and execution is logged in :class:`KiChatActionRecord` scoped strictly
to ``company_id`` and ``thread_id``.
"""

from __future__ import annotations

import enum
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.models import DEFAULT_UNIT_CODE
from myntos.domain.faktura.service import LineInput as FakturaLineInput
from myntos.domain.faktura.totals import line_net
from myntos.domain.identity.models import User
from myntos.domain.ki.errors import (
    InvalidKiBackendConfigError,
    KiChatThreadNotFoundError,
    KiTurnedOffError,
)
from myntos.domain.ki.models import JSON_DOCUMENT, KiChatThread
from myntos.domain.ledger import cashflow, landbruk, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import UnknownCashFlowTypeError
from myntos.domain.ledger.models import MONEY, Company, Party, PartyType, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.manuelt_bilag import service as manuelt_bilag_service
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import QuoteKind
from myntos.domain.tilbud.service import QuoteLineInput

logger = logging.getLogger(__name__)

MAX_ACTIONS_PER_MESSAGE = 3

_OPEN_ACTION_FENCE_RE = re.compile(
    r"^ {0,3}(`{3,}|~{3,})[ \t]*myntos-action[ \t]*$",
    re.IGNORECASE,
)

# Simple deterministic Norwegian prompt patterns for prepare_action_from_prompt.
_PROMPT_DRAFT_RE = re.compile(
    r"(?i)(?:lag|opprett|utkast)\s+(?:et\s+|en\s+)?(?P<kind>fakturautkast|faktura|tilbud|tilbudsutkast)"
    r"\s+til\s+(?P<buyer>[^,.;]+?)\s+(?:på|for)\s+(?P<amount>\d[\d\s.,]*)\s*(?:kr|nok)"
    r"(?:\s+(?:for|om|gjelder)\s+(?P<desc>.+))?$"
)


class ChatActionType(enum.StrEnum):
    """Supported confirm-before-creating action proposals in KI chat.

    Accounting threads (``scope == 'books'``) only allow the four books action
    types; employee portal threads (``scope == 'employee'``) only allow
    ``registrer_timer``.
    """

    UTKAST_FAKTURA = "utkast_faktura"
    UTKAST_TILBUD = "utkast_tilbud"
    UTKAST_MANUELT_BILAG = "utkast_manuelt_bilag"
    UTKAST_KONTANTSTROM = "utkast_kontantstrom"
    REGISTRER_TIMER = "registrer_timer"


class ChatActionStatus(enum.StrEnum):
    """Lifecycle of a persisted KI chat action proposal."""

    FORESLATT = "foreslatt"
    UTFORT = "utfort"


# --- Errors (inherit from KiError subclasses mapped in api/errors.py) ----------------


class ChatActionNotFoundError(KiChatThreadNotFoundError):
    """No such KI chat action proposal in this company and thread (HTTP 404)."""


class InvalidChatActionError(InvalidKiBackendConfigError):
    """The proposed KI chat action failed validation or accounting sanity checks (HTTP 422)."""


class ChatActionAlreadyExecutedError(KiTurnedOffError):
    """This KI chat action proposal has already been executed (HTTP 409)."""


# --- ORM model -----------------------------------------------------------------------


class KiChatActionRecord(Base):
    """Persisted KI chat action proposal and execution audit trail.

    Strictly scoped to ``company_id`` and ``thread_id`` with ``ON DELETE CASCADE``.
    ``executed_by_user_id`` uses ``ON DELETE SET NULL`` for GDPR account erasure.
    """

    __tablename__ = "ki_chat_action"
    __table_args__ = (
        Index("ix_ki_chat_action_company_thr", "company_id", "thread_id"),
        Index("ix_ki_chat_action_msg", "message_id"),
        CheckConstraint(
            "action_type IN ('utkast_faktura', 'utkast_tilbud', "
            "'utkast_manuelt_bilag', 'utkast_kontantstrom', 'registrer_timer')",
            name="type_valid",
        ),
        CheckConstraint("status IN ('foreslatt', 'utfort')", name="status_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_ki_chat_action_company"),
        nullable=False,
    )
    thread_id: Mapped[int] = mapped_column(
        ForeignKey("ki_chat_thread.id", ondelete="CASCADE", name="fk_ki_chat_action_thread"),
        nullable=False,
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("ki_chat_message.id", ondelete="CASCADE", name="fk_ki_chat_action_msg"),
        nullable=True,
    )
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    preview_total: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, default=dict
    )
    warnings_json: Mapped[list[Any]] = mapped_column(JSON_DOCUMENT, nullable=False, default=list)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ChatActionStatus.FORESLATT.value
    )
    result_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    result_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    result_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    executed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ki_chat_action_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --- Strict Pydantic proposal schemas (Decimal only) ---------------------------------


def _coerce_decimal(value: object) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("beløp kan ikke være boolsk")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("ugyldig desimaltall")
        return value
    if isinstance(value, (int, float)):
        # Convert JSON numbers via str so 12.5 -> Decimal("12.5") without binary artifacts.
        parsed = Decimal(str(value))
        if not parsed.is_finite():
            raise ValueError("ugyldig desimaltall")
        return parsed
    if isinstance(value, str):
        cleaned = value.strip().replace(" ", "").replace(",", ".")
        if not cleaned:
            raise ValueError("tomt tall")
        try:
            parsed = Decimal(cleaned)
        except InvalidOperation as error:
            raise ValueError("ugyldig tallformat") from error
        if not parsed.is_finite():
            raise ValueError("ugyldig desimaltall")
        return parsed
    raise ValueError("forventet desimaltall")


class DraftInvoiceLinePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(default=Decimal("1"), gt=Decimal("0"))
    unit_price: Decimal = Field(ge=Decimal("0"))
    tax_code: str = Field(default="3", max_length=16)
    unit_code: str = Field(default=DEFAULT_UNIT_CODE, max_length=16)

    @field_validator("quantity", "unit_price", mode="before")
    @classmethod
    def _dec(cls, value: object) -> Decimal:
        return _coerce_decimal(value)

    @field_validator("tax_code", mode="before")
    @classmethod
    def _clean_tax(cls, value: object) -> str:
        code = str(value).strip()
        if code not in SALES_TAX_OPTIONS_BY_CODE:
            raise ValueError(f"ukjent salgsmva-kode: {code}")
        return code

    @field_validator("unit_code", mode="before")
    @classmethod
    def _clean_unit(cls, value: object) -> str:
        raw = str(value or DEFAULT_UNIT_CODE).strip().upper()
        alias = {"STK": "EA", "TIME": "HUR", "TIMER": "HUR", "DAG": "DAY", "MND": "MON"}
        resolved = alias.get(raw, raw)
        return resolved if resolved in UNIT_CODES else DEFAULT_UNIT_CODE


class DraftInvoiceActionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    party_id: int | None = Field(default=None, ge=1)
    buyer_name: str | None = Field(default=None, max_length=255)
    due_days: int = Field(default=14, ge=0, le=365)
    note: str | None = Field(default=None, max_length=1000)
    lines: list[DraftInvoiceLinePayload] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def _require_buyer(self) -> DraftInvoiceActionPayload:
        if self.party_id is None and not (self.buyer_name or "").strip():
            raise ValueError("fakturautkast må ha enten party_id eller buyer_name")
        if self.buyer_name is not None:
            self.buyer_name = self.buyer_name.strip() or None
        return self


class DraftQuoteLinePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: str = Field(min_length=1, max_length=255)
    quantity: Decimal = Field(default=Decimal("1"), gt=Decimal("0"))
    unit_price: Decimal = Field(ge=Decimal("0"))
    tax_code: str = Field(default="3", max_length=16)
    unit: str = Field(default="stk", min_length=1, max_length=32)

    @field_validator("quantity", "unit_price", mode="before")
    @classmethod
    def _dec(cls, value: object) -> Decimal:
        return _coerce_decimal(value)

    @field_validator("tax_code", mode="before")
    @classmethod
    def _clean_tax(cls, value: object) -> str:
        code = str(value).strip()
        if code not in SALES_TAX_OPTIONS_BY_CODE:
            raise ValueError(f"ukjent salgsmva-kode: {code}")
        return code


class DraftQuoteActionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    party_id: int | None = Field(default=None, ge=1)
    buyer_name: str | None = Field(default=None, max_length=255)
    valid_days: int = Field(default=30, ge=1, le=365)
    intro_text: str | None = Field(default=None, max_length=2000)
    lines: list[DraftQuoteLinePayload] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def _require_buyer(self) -> DraftQuoteActionPayload:
        if self.party_id is None and not (self.buyer_name or "").strip():
            raise ValueError("tilbudsutkast må ha enten party_id eller buyer_name")
        if self.buyer_name is not None:
            self.buyer_name = self.buyer_name.strip() or None
        return self


class ManualVoucherLinePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account_number: str = Field(min_length=1, max_length=32)
    debit: Decimal = Field(default=ZERO, ge=ZERO)
    credit: Decimal = Field(default=ZERO, ge=ZERO)
    description: str | None = Field(default=None, max_length=255)
    tax_code: str | None = Field(default=None, max_length=16)
    party_id: int | None = Field(default=None, ge=1)

    @field_validator("debit", "credit", mode="before")
    @classmethod
    def _dec(cls, value: object) -> Decimal:
        if value is None or value == "":
            return ZERO
        return quantize_money(_coerce_decimal(value))

    @model_validator(mode="after")
    def _one_side_positive(self) -> ManualVoucherLinePayload:
        self.account_number = self.account_number.strip()
        both_pos = self.debit > ZERO and self.credit > ZERO
        both_zero = self.debit == ZERO and self.credit == ZERO
        if both_pos or both_zero:
            raise ValueError("hver bilagslinje må ha beløp på enten debet eller kredit, ikke begge")
        return self


class ManualVoucherActionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    occurred_on: date
    description: str = Field(min_length=1, max_length=255)
    explanation: str = Field(default="", max_length=4000)
    lines: list[ManualVoucherLinePayload] = Field(min_length=2, max_length=50)

    @model_validator(mode="after")
    def _balanced_and_explained(self) -> ManualVoucherActionPayload:
        self.description = self.description.strip()
        if not self.description:
            raise ValueError("beskrivelse mangler")
        total_debit = sum((ln.debit for ln in self.lines), ZERO)
        total_credit = sum((ln.credit for ln in self.lines), ZERO)
        if total_debit <= ZERO or total_debit != total_credit:
            raise ValueError(
                f"manuelt bilag må balansere (debet {total_debit} != kredit {total_credit})"
            )
        cleaned_expl = self.explanation.strip()
        if len(cleaned_expl) < manuelt_bilag_service.MIN_EXPLANATION:
            cleaned_expl = f"Bokført etter godkjent forslag fra KI-chat: {self.description}"
        self.explanation = cleaned_expl[: manuelt_bilag_service.MAX_EXPLANATION]
        return self


class CashFlowActionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    direction: Literal["inn", "ut"]
    type_code: str = Field(min_length=1, max_length=64)
    gross_amount: Decimal = Field(gt=ZERO)
    occurred_on: date
    description: str = Field(min_length=1, max_length=255)
    tax_code: str | None = Field(default=None, max_length=16)
    payment_method: Literal["bank", "kontant"] = "bank"
    party_id: int | None = Field(default=None, ge=1)

    @field_validator("gross_amount", mode="before")
    @classmethod
    def _dec(cls, value: object) -> Decimal:
        return quantize_money(_coerce_decimal(value))

    @model_validator(mode="after")
    def _check_type_and_direction(self) -> CashFlowActionPayload:
        self.type_code = self.type_code.strip()
        self.description = self.description.strip()
        if not self.description:
            raise ValueError("beskrivelse mangler")
        try:
            entry_type = cashflow.get_type(self.type_code)
        except UnknownCashFlowTypeError as error:
            raise ValueError(str(error)) from error
        expected = CashFlowDirection.INN if self.direction == "inn" else CashFlowDirection.UT
        if entry_type.direction is not expected:
            raise ValueError(
                f"type_code {self.type_code!r} har retning {entry_type.direction.value}, "
                f"ikke {self.direction}"
            )
        return self


class ChatActionProposal(BaseModel):
    """Structured confirm-before-creating action attached to an assistant reply."""

    action_id: int | None = Field(
        default=None,
        description="Persisted proposal id on this chat message (used by POST .../utfor-forslag).",
    )
    action_type: ChatActionType = Field(
        description=(
            "`utkast_faktura`, `utkast_tilbud`, `utkast_manuelt_bilag`, or `utkast_kontantstrom`."
        )
    )
    title: str = Field(description="Short Norwegian heading for the proposal card.")
    summary: str = Field(description="Concise Norwegian summary of what will be created.")
    requires_confirmation: bool = Field(
        default=True,
        description="Always true: Myntos KI never creates or posts without explicit confirmation.",
    )
    preview_total: Decimal | None = Field(
        default=None,
        description="Estimated gross/voucher total in NOK for display before confirmation.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Non-blocking Norwegian notices or verification findings.",
    )
    payload: dict[str, Any] = Field(
        description="Server-validated action payload that will be executed upon confirmation."
    )
    executed: bool = Field(
        default=False,
        description="Whether this proposal has already been confirmed and executed.",
    )
    result_kind: str | None = None
    result_id: int | None = None
    result_label: str | None = None
    result_url: str | None = None


@dataclass(frozen=True)
class ChatActionExecutionResult:
    """Result returned after confirming and executing one KI chat action proposal."""

    action_id: int
    action_type: ChatActionType
    result_kind: str
    result_id: int
    result_label: str
    result_url: str
    summary: str


# --- Prompt instructions for /ki/ chat -----------------------------------------------


def prompt_instructions(*, today: date, vat_registered: bool) -> str:
    """System-prompt instructions teaching Løynd the optional ``myntos-action`` block."""
    default_sales_tax = "3" if vat_registered else "0"
    today_iso = today.isoformat()
    return (
        "8. Handlingsforslag (utkast og bilag): Når brukeren uttrykkelig ber deg opprette et "
        "fakturautkast, tilbudsutkast, manuelt bilag eller kontantstrøm-bilag, kan du legge ved "
        "en eller flere `myntos-action`-blokker helt til slutt i svaret (høyst 3 per svar). "
        "Myntos viser da et bekreftelseskort der brukeren selv må klikke «Bekreft og opprett "
        "utkast» eller «Bekreft og bokfør». Du skal ALDRI påstå at fakturaen, tilbudet eller "
        "bilaget allerede er opprettet, utstedt, sendt eller bokført: si tydelig at det er et "
        "forslag brukeren må bekrefte først. Foreslå aldri å utstede eller sende en faktura.\n"
        "   Gyldige `action_type`-verdier:\n"
        "   - `utkast_faktura`: `buyer_name` (eller `party_id`), `due_days` (f.eks. 14), "
        '`lines`: `[{"description", "quantity", "unit_price", "tax_code" '
        f'(standard "{default_sales_tax}")}}]`\n'
        "   - `utkast_tilbud`: `buyer_name` (eller `party_id`), `valid_days` (f.eks. 30), "
        '`lines`: `[{"description", "quantity", "unit_price", "tax_code", "unit"}]`\n'
        "   - `utkast_manuelt_bilag`: `occurred_on` (YYYY-MM-DD, f.eks. "
        f'"{today_iso}"), `description`, `explanation` (minst 10 tegn), `lines`: minst 2 '
        "balanserte linjer med `account_number`, `debit`, `credit` (som desimalstrenger, "
        "sum debet == sum kredit)\n"
        '   - `utkast_kontantstrom`: `direction` ("inn" eller "ut"), `type_code` '
        '(f.eks. "datakostnad", "varekjop", "salg_hoy_sats"), `gross_amount`, '
        "`occurred_on`, `description`, valgfri `tax_code` og `payment_method` "
        '("bank" eller "kontant")\n'
        "   Format:\n"
        "   ```myntos-action\n"
        '   {"action_type": "utkast_faktura", "title": "Fakturautkast til Nordlys AS", '
        '"payload": {"buyer_name": "Nordlys AS", "due_days": 14, "lines": [{"description": '
        f'"Konsulentbistand", "quantity": "10", "unit_price": "1200.00", "tax_code": '
        f'"{default_sales_tax}"}}]}}\n'
        "   ```\n"
        "   Bruk bare beløp som desimalstrenger (aldri flyttall), og legg bare ved "
        "`myntos-action` når brukeren faktisk ber om å opprette noe."
    )


# --- Streaming & non-streaming fence parser ------------------------------------------


def _could_be_action_fence(prefix: str) -> bool:
    idx = 0
    length = len(prefix)
    while idx < length and idx < 3 and prefix[idx] == " ":
        idx += 1
    if idx == length:
        return True
    fence_char = prefix[idx]
    if fence_char not in ("`", "~"):
        return False
    start = idx
    while idx < length and prefix[idx] == fence_char:
        idx += 1
    if idx == length:
        return True
    if idx - start < 3:
        return False
    while idx < length and prefix[idx] in (" ", "\t"):
        idx += 1
    if idx == length:
        return True
    rest = prefix[idx:]
    target = "myntos-action"
    if len(rest) <= len(target):
        return target.startswith(rest.lower())
    if rest[: len(target)].lower() != target:
        return False
    return all(ch in (" ", "\t") for ch in rest[len(target) :])


def _is_closing_fence(line: str, *, fence_char: str, fence_len: int) -> bool:
    stripped = line.rstrip("\r")
    idx = 0
    length = len(stripped)
    while idx < length and idx < 3 and stripped[idx] == " ":
        idx += 1
    start = idx
    while idx < length and stripped[idx] == fence_char:
        idx += 1
    if idx - start < fence_len:
        return False
    return all(ch in (" ", "\t") for ch in stripped[idx:])


@dataclass(frozen=True)
class ActionStreamStep:
    """Text safe to emit as markdown and any closed ````myntos-action```` blocks."""

    text: str
    action_blocks: tuple[str, ...] = ()


class ActionStreamFilter:
    """Separates fenced ````myntos-action```` blocks from streamed markdown cleanly."""

    def __init__(self) -> None:
        self._at_line_start = True
        self._pending = ""
        self._in_action = False
        self._fence_char = ""
        self._fence_len = 0
        self._lines: list[str] = []
        self._current_line = ""

    def feed(self, chunk: str) -> ActionStreamStep:
        if not chunk:
            return ActionStreamStep(text="")
        out: list[str] = []
        blocks: list[str] = []
        i = 0
        n = len(chunk)

        while i < n:
            if self._in_action:
                nl = chunk.find("\n", i)
                if nl == -1:
                    self._current_line += chunk[i:]
                    break
                self._current_line += chunk[i:nl]
                line = self._current_line
                self._current_line = ""
                i = nl + 1
                if _is_closing_fence(line, fence_char=self._fence_char, fence_len=self._fence_len):
                    blocks.append("\n".join(self._lines))
                    self._lines = []
                    self._in_action = False
                    self._fence_char = ""
                    self._fence_len = 0
                    self._at_line_start = True
                else:
                    self._lines.append(line.rstrip("\r"))
                continue

            if not self._at_line_start:
                nl = chunk.find("\n", i)
                if nl == -1:
                    out.append(chunk[i:])
                    break
                out.append(chunk[i : nl + 1])
                self._at_line_start = True
                i = nl + 1
                continue

            ch = chunk[i]
            i += 1
            if ch == "\n":
                match = _OPEN_ACTION_FENCE_RE.match(self._pending.rstrip("\r"))
                if match is not None:
                    fence = match.group(1)
                    self._in_action = True
                    self._fence_char = fence[0]
                    self._fence_len = len(fence)
                    self._lines = []
                    self._current_line = ""
                    self._pending = ""
                else:
                    out.append(self._pending + "\n")
                    self._pending = ""
                    self._at_line_start = True
                continue

            self._pending += ch
            if not _could_be_action_fence(self._pending.rstrip("\r")):
                out.append(self._pending)
                self._pending = ""
                self._at_line_start = False

        return ActionStreamStep(text="".join(out), action_blocks=tuple(blocks))

    def finish(self) -> ActionStreamStep:
        out: list[str] = []
        blocks: list[str] = []
        if self._in_action:
            if self._current_line:
                if _is_closing_fence(
                    self._current_line,
                    fence_char=self._fence_char,
                    fence_len=self._fence_len,
                ):
                    blocks.append("\n".join(self._lines))
                else:
                    self._lines.append(self._current_line.rstrip("\r"))
                    blocks.append("\n".join(self._lines))
            elif self._lines:
                blocks.append("\n".join(self._lines))
            self._lines = []
            self._current_line = ""
            self._in_action = False
        elif self._pending:
            if _OPEN_ACTION_FENCE_RE.match(self._pending.rstrip("\r")) is None:
                out.append(self._pending)
            self._pending = ""
        self._at_line_start = True
        return ActionStreamStep(text="".join(out), action_blocks=tuple(blocks))


def extract_action_blocks(raw_answer: str) -> tuple[str, tuple[str, ...]]:
    """Strip ````myntos-action```` blocks from ``raw_answer`` and return clean text + raw JSONs."""
    stream_filter = ActionStreamFilter()
    step = stream_filter.feed(raw_answer)
    tail = stream_filter.finish()
    text = re.sub(r"\n{3,}", "\n\n", (step.text + tail.text).replace("\r\n", "\n")).strip()
    return text, (*step.action_blocks, *tail.action_blocks)


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text, parse_float=Decimal)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1], parse_float=Decimal)
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _kr(amount: Decimal) -> str:
    return f"{quantize_money(amount):,.2f}".replace(",", " ").replace(".", ",")


async def _lookup_sales_rate(
    db: AsyncSession, company: Company, tax_code: str, on: date
) -> Decimal:
    tax = await db.scalar(
        select(TaxCode).where(TaxCode.company_id == company.id, TaxCode.code == tax_code)
    )
    if tax is None:
        return ZERO
    await db.refresh(tax, ["rates"])
    try:
        return posting.rate_on(tax, on)
    except posting.PostingError:
        return ZERO


async def _resolve_customer_hint(
    db: AsyncSession, company: Company, *, party_id: int | None, buyer_name: str | None
) -> tuple[int | None, str | None]:
    """Validate optional ``party_id`` or match exact customer name scoped to ``company``."""
    if party_id is not None:
        party = await db.scalar(
            select(Party).where(
                Party.id == party_id,
                Party.company_id == company.id,
                Party.party_type == PartyType.KUNDE,
            )
        )
        if party is not None:
            return party.id, party.name
        return None, buyer_name
    if buyer_name:
        matches = list(
            await db.scalars(
                select(Party).where(
                    Party.company_id == company.id,
                    Party.party_type == PartyType.KUNDE,
                    Party.name.ilike(buyer_name.strip()),
                )
            )
        )
        if len(matches) == 1:
            return matches[0].id, matches[0].name
    return None, buyer_name


async def validate_action_block(
    db: AsyncSession,
    *,
    company: Company,
    raw_block: str,
    today: date,
) -> ChatActionProposal | None:
    """Parse and server-validate one raw ``myntos-action`` JSON block, returning None if invalid."""
    obj = _extract_json_dict(raw_block)
    if obj is None:
        return None
    raw_type = obj.get("action_type") or obj.get("type")
    if not isinstance(raw_type, str):
        return None
    try:
        action_type = ChatActionType(raw_type.strip().lower())
    except ValueError:
        return None

    raw_payload = obj.get("payload")
    if not isinstance(raw_payload, dict):
        # Allow flat JSON where payload fields sit at top level beside action_type.
        raw_payload = {
            k: v for k, v in obj.items() if k not in ("action_type", "type", "title", "summary")
        }

    # Never accept LLM-supplied title/summary strings on confirmation cards:
    # prompt-injected voucher text could otherwise display a deceptive headline
    # over an action payload. Always derive titles and summaries deterministically
    # from the validated payload on the server.
    return await build_validated_proposal(
        db,
        company=company,
        action_type=action_type,
        raw_payload=raw_payload,
        today=today,
        custom_title=None,
        custom_summary=None,
    )


async def build_validated_proposal(
    db: AsyncSession,
    *,
    company: Company,
    action_type: ChatActionType,
    raw_payload: dict[str, Any],
    today: date,
    custom_title: str | None = None,
    custom_summary: str | None = None,
) -> ChatActionProposal | None:
    """Validate an action payload against the company's real books, returning None if unsafe."""
    warnings: list[str] = []
    vat_reg = vatstatus.registered_on(company, today)

    if action_type is ChatActionType.UTKAST_FAKTURA:
        try:
            inv_payload = DraftInvoiceActionPayload.model_validate(raw_payload)
        except ValidationError:
            return None
        resolved_party_id, resolved_name = await _resolve_customer_hint(
            db, company, party_id=inv_payload.party_id, buyer_name=inv_payload.buyer_name
        )
        inv_payload.party_id = resolved_party_id
        if resolved_name:
            inv_payload.buyer_name = resolved_name
        if inv_payload.party_id is None and not inv_payload.buyer_name:
            return None

        gross_est = ZERO
        for ln in inv_payload.lines:
            if not vat_reg and ln.tax_code in ("3", "31", "33"):
                ln.tax_code = "0"
                warnings.append(
                    "Selskapet er ikke mva-registrert, så mva-koden på fakturalinjen ble "
                    "satt til 0."
                )
            rate = await _lookup_sales_rate(db, company, ln.tax_code, today)
            net = line_net(quantity=ln.quantity, unit_price=ln.unit_price, discount_rate=ZERO)
            vat = posting.compute_tax(net, rate)
            gross_est += net + vat
        buyer_label = inv_payload.buyer_name or f"kunde #{inv_payload.party_id}"
        title = custom_title or f"Fakturautkast til {buyer_label}"
        summary = (
            custom_summary
            or f"Oppretter et fakturautkast til {buyer_label} ({len(inv_payload.lines)} linjer, "
            f"sum ca. {_kr(gross_est)} kr inkl. mva, forfall om {inv_payload.due_days} dager). "
            "Utkastet blir ikke utstedt eller sendt."
        )
        return ChatActionProposal(
            action_type=action_type,
            title=title[:200],
            summary=summary[:500],
            requires_confirmation=True,
            preview_total=quantize_money(gross_est),
            warnings=list(dict.fromkeys(warnings)),
            payload=inv_payload.model_dump(mode="json"),
        )

    if action_type is ChatActionType.UTKAST_TILBUD:
        try:
            quote_payload = DraftQuoteActionPayload.model_validate(raw_payload)
        except ValidationError:
            return None
        resolved_party_id, resolved_name = await _resolve_customer_hint(
            db, company, party_id=quote_payload.party_id, buyer_name=quote_payload.buyer_name
        )
        quote_payload.party_id = resolved_party_id
        if resolved_name:
            quote_payload.buyer_name = resolved_name
        if quote_payload.party_id is None and not quote_payload.buyer_name:
            return None

        gross_est = ZERO
        for qline in quote_payload.lines:
            if not vat_reg and qline.tax_code in ("3", "31", "33"):
                qline.tax_code = "0"
                warnings.append(
                    "Selskapet er ikke mva-registrert, så mva-koden på tilbudslinjen ble "
                    "satt til 0."
                )
            rate = await _lookup_sales_rate(db, company, qline.tax_code, today)
            net = line_net(quantity=qline.quantity, unit_price=qline.unit_price, discount_rate=ZERO)
            vat = posting.compute_tax(net, rate)
            gross_est += net + vat
        buyer_label = quote_payload.buyer_name or f"kunde #{quote_payload.party_id}"
        title = custom_title or f"Tilbudsutkast til {buyer_label}"
        summary = (
            custom_summary
            or f"Oppretter et tilbudsutkast til {buyer_label} ({len(quote_payload.lines)} linjer, "
            f"sum ca. {_kr(gross_est)} kr inkl. mva, gyldig i {quote_payload.valid_days} dager)."
        )
        return ChatActionProposal(
            action_type=action_type,
            title=title[:200],
            summary=summary[:500],
            requires_confirmation=True,
            preview_total=quantize_money(gross_est),
            warnings=list(dict.fromkeys(warnings)),
            payload=quote_payload.model_dump(mode="json"),
        )

    if action_type is ChatActionType.UTKAST_MANUELT_BILAG:
        try:
            mv_payload = ManualVoucherActionPayload.model_validate(raw_payload)
        except ValidationError:
            return None
        voucher_input = manuelt_bilag_service.VoucherInput(
            occurred_on=mv_payload.occurred_on,
            description=mv_payload.description,
            explanation=mv_payload.explanation,
            lines=[
                manuelt_bilag_service.LineInput(
                    account_number=ln.account_number,
                    debit=ln.debit,
                    credit=ln.credit,
                    description=ln.description,
                    party_pk=ln.party_id,
                    tax_code=ln.tax_code,
                )
                for ln in mv_payload.lines
            ],
        )
        review = await manuelt_bilag_service.review(
            db, company=company, entry=voucher_input, today=today
        )
        if not review.postable:
            # Never propose an unpostable / unbalanced / locked-period manual voucher.
            return None
        warnings.extend(f.message for f in review.findings)
        title = custom_title or f"Forslag til manuelt bilag: {mv_payload.description}"
        summary = (
            custom_summary
            or f"Balansert manuelt bilag per {mv_payload.occurred_on.isoformat()} på "
            f"{_kr(review.total_debit)} kr ({len(mv_payload.lines)} linjer). "
            "Bokføres først når du bekrefter."
        )
        return ChatActionProposal(
            action_type=action_type,
            title=title[:200],
            summary=summary[:500],
            requires_confirmation=True,
            preview_total=review.total_debit,
            warnings=list(dict.fromkeys(warnings)),
            payload=mv_payload.model_dump(mode="json"),
        )

    if action_type is not ChatActionType.UTKAST_KONTANTSTROM:
        return None

    # UTKAST_KONTANTSTROM
    try:
        cf_payload = CashFlowActionPayload.model_validate(raw_payload)
    except ValidationError:
        return None
    entry_type = cashflow.get_type(cf_payload.type_code)
    if entry_type.segment is not None and entry_type.segment not in landbruk.segments_for(company):
        return None
    if cf_payload.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == cf_payload.party_id, Party.company_id == company.id)
        )
        if party is None:
            cf_payload.party_id = None
    if await period_locks.is_period_locked(
        db, company=company, year=cf_payload.occurred_on.year, month=cf_payload.occurred_on.month
    ):
        period_label = f"{cf_payload.occurred_on.year:04d}-{cf_payload.occurred_on.month:02d}"
        warnings.append(f"Perioden {period_label} er låst og må låses opp før bokføring.")
    dir_label = "Innbetaling" if cf_payload.direction == "inn" else "Utbetaling"
    title = custom_title or f"{dir_label}: {cf_payload.description}"
    summary = (
        custom_summary
        or f"Fører {entry_type.label.lower()} ({cf_payload.type_code}) på "
        f"{_kr(cf_payload.gross_amount)} kr per {cf_payload.occurred_on.isoformat()} via "
        f"{cf_payload.payment_method}. Bokføres først når du bekrefter."
    )
    return ChatActionProposal(
        action_type=action_type,
        title=title[:200],
        summary=summary[:500],
        requires_confirmation=True,
        preview_total=cf_payload.gross_amount,
        warnings=list(dict.fromkeys(warnings)),
        payload=cf_payload.model_dump(mode="json"),
    )


async def extract_and_validate_actions(
    db: AsyncSession,
    *,
    company: Company,
    raw_answer: str,
    today: date,
) -> tuple[str, list[ChatActionProposal]]:
    """Strip ``myntos-action`` blocks from ``raw_answer`` and return clean text + valid actions."""
    clean_text, raw_blocks = extract_action_blocks(raw_answer)
    proposals: list[ChatActionProposal] = []
    for raw_block in raw_blocks:
        if len(proposals) >= MAX_ACTIONS_PER_MESSAGE:
            break
        validated = await validate_action_block(
            db, company=company, raw_block=raw_block, today=today
        )
        if validated is not None:
            proposals.append(validated)
    return clean_text, proposals


async def prepare_action_from_prompt(
    db: AsyncSession,
    *,
    company: Company,
    prompt: str,
    today: date,
) -> ChatActionProposal | None:
    """Deterministic helper that extracts a validated proposal from structured prompt text.

    Accepts either a fenced ``myntos-action`` block, raw JSON object, or a direct
    Norwegian draft request (e.g. ``Lag fakturautkast til Nordlys AS på 10000 kr for rådgivning``).
    """
    _, raw_blocks = extract_action_blocks(prompt)
    if raw_blocks:
        return await validate_action_block(
            db, company=company, raw_block=raw_blocks[0], today=today
        )

    if prompt.strip().startswith("{"):
        return await validate_action_block(db, company=company, raw_block=prompt, today=today)

    match = _PROMPT_DRAFT_RE.match(prompt.strip())
    if match is None:
        return None
    kind = match.group("kind").lower()
    buyer = match.group("buyer").strip()
    raw_amt = match.group("amount").strip()
    desc = (match.group("desc") or "Leveranse iht. avtale").strip().rstrip(".")
    try:
        amount = quantize_money(_coerce_decimal(raw_amt))
    except ValueError:
        return None
    if amount <= ZERO:
        return None

    default_tax = "3" if vatstatus.registered_on(company, today) else "0"
    if kind.startswith("tilbud"):
        return await build_validated_proposal(
            db,
            company=company,
            action_type=ChatActionType.UTKAST_TILBUD,
            raw_payload={
                "buyer_name": buyer,
                "valid_days": 30,
                "lines": [
                    {
                        "description": desc,
                        "quantity": "1",
                        "unit_price": str(amount),
                        "tax_code": default_tax,
                        "unit": "stk",
                    }
                ],
            },
            today=today,
        )
    return await build_validated_proposal(
        db,
        company=company,
        action_type=ChatActionType.UTKAST_FAKTURA,
        raw_payload={
            "buyer_name": buyer,
            "due_days": 14,
            "lines": [
                {
                    "description": desc,
                    "quantity": "1",
                    "unit_price": str(amount),
                    "tax_code": default_tax,
                }
            ],
        },
        today=today,
    )


# --- Persistence helpers -------------------------------------------------------------


def record_to_proposal(row: KiChatActionRecord) -> ChatActionProposal:
    """Serialize one persisted :class:`KiChatActionRecord` into API shape."""
    return ChatActionProposal(
        action_id=row.id,
        action_type=ChatActionType(row.action_type),
        title=row.title,
        summary=row.summary,
        requires_confirmation=True,
        preview_total=row.preview_total,
        warnings=[str(w) for w in (row.warnings_json or [])],
        payload=dict(row.payload_json or {}),
        executed=row.status == ChatActionStatus.UTFORT.value,
        result_kind=row.result_kind,
        result_id=row.result_id,
        result_label=row.result_label,
        result_url=row.result_url,
    )


async def save_proposed_actions(
    db: AsyncSession,
    *,
    company_id: int,
    thread_id: int,
    message_id: int,
    proposals: Sequence[ChatActionProposal],
) -> list[ChatActionProposal]:
    """Persist validated action proposals attached to an assistant chat message."""
    saved: list[ChatActionProposal] = []
    now = utc_now()
    for item in proposals[:MAX_ACTIONS_PER_MESSAGE]:
        row = KiChatActionRecord(
            company_id=company_id,
            thread_id=thread_id,
            message_id=message_id,
            action_type=item.action_type.value,
            title=item.title[:200],
            summary=item.summary[:500],
            preview_total=item.preview_total,
            payload_json=dict(item.payload),
            warnings_json=list(item.warnings),
            status=ChatActionStatus.FORESLATT.value,
            created_at=now,
        )
        db.add(row)
        await db.flush()
        saved.append(record_to_proposal(row))
    return saved


async def load_actions_for_messages(
    db: AsyncSession, *, company_id: int, message_ids: Sequence[int]
) -> dict[int, list[ChatActionProposal]]:
    """Load persisted proposals grouped by ``message_id``, scoped strictly to ``company_id``."""
    if not message_ids:
        return {}
    rows = list(
        await db.scalars(
            select(KiChatActionRecord)
            .where(
                KiChatActionRecord.company_id == company_id,
                KiChatActionRecord.message_id.in_(list(message_ids)),
            )
            .order_by(KiChatActionRecord.id.asc())
        )
    )
    grouped: dict[int, list[ChatActionProposal]] = {}
    for row in rows:
        if row.message_id is not None:
            grouped.setdefault(row.message_id, []).append(record_to_proposal(row))
    return grouped


# --- Execution (confirm-before-creating) ---------------------------------------------


async def execute_chat_action(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    thread: KiChatThread,
    action_id: int | None = None,
    action_type: ChatActionType | None = None,
    payload: dict[str, Any] | None = None,
    agent_key_id: int | None = None,
    today: date | None = None,
) -> ChatActionExecutionResult:
    """Execute one explicitly confirmed KI chat proposal and log the execution.

    Accepts either a persisted ``action_id`` belonging to ``(company, thread)`` or
    an explicit ``action_type`` + ``payload``. Never auto-issues sales invoices or
    quotes; enforces open period locks before posting manual or cash-flow vouchers.
    """
    current_day = today or utc_now().date()
    record: KiChatActionRecord | None = None

    if action_id is not None:
        record = await db.scalar(
            select(KiChatActionRecord)
            .where(
                KiChatActionRecord.id == action_id,
                KiChatActionRecord.company_id == company.id,
                KiChatActionRecord.thread_id == thread.id,
            )
            .with_for_update()
        )
        if record is None:
            raise ChatActionNotFoundError("finner ikke handlingsforslaget i denne KI-samtalen")
        if record.status == ChatActionStatus.UTFORT.value:
            raise ChatActionAlreadyExecutedError("dette handlingsforslaget er allerede utført")
        resolved_type = ChatActionType(record.action_type)
        resolved_payload = dict(record.payload_json or {})
    else:
        if action_type is None or payload is None:
            raise InvalidChatActionError("oppgi enten action_id eller både action_type og payload")
        resolved_type = action_type
        resolved_payload = dict(payload)

    result_kind: str
    result_id: int
    result_label: str
    result_url: str
    summary: str

    if resolved_type is ChatActionType.UTKAST_FAKTURA:
        try:
            inv_req = DraftInvoiceActionPayload.model_validate(resolved_payload)
        except ValidationError as error:
            raise InvalidChatActionError(f"ugyldig fakturaforslag: {error}") from error
        resolved_party_id, resolved_name = await _resolve_customer_hint(
            db, company, party_id=inv_req.party_id, buyer_name=inv_req.buyer_name
        )
        due_date = current_day + timedelta(days=inv_req.due_days)
        doc = await faktura_service.create_draft(
            db,
            company=company,
            party_pk=resolved_party_id,
            buyer_name=resolved_name,
            due_date=due_date,
            note=inv_req.note,
            lines=[
                FakturaLineInput(
                    description=ln.description,
                    quantity=ln.quantity,
                    unit_price=ln.unit_price,
                    tax_code=ln.tax_code,
                    unit_code=ln.unit_code,
                )
                for ln in inv_req.lines
            ],
            today=current_day,
        )
        result_kind = "faktura_utkast"
        result_id = doc.id
        result_label = f"Fakturautkast #{doc.id} til {doc.buyer_name or 'kunde'}"
        result_url = f"/faktura/#utkast-{doc.id}"
        summary = f"Opprettet fakturautkast til {doc.buyer_name or 'kunde'} (ikke utstedt)."

    elif resolved_type is ChatActionType.UTKAST_TILBUD:
        try:
            quote_req = DraftQuoteActionPayload.model_validate(resolved_payload)
        except ValidationError as error:
            raise InvalidChatActionError(f"ugyldig tilbudsforslag: {error}") from error
        resolved_party_id, resolved_name = await _resolve_customer_hint(
            db, company, party_id=quote_req.party_id, buyer_name=quote_req.buyer_name
        )
        valid_until = current_day + timedelta(days=quote_req.valid_days)
        quote = await tilbud_service.create_quote(
            db,
            company=company,
            kind=QuoteKind.TILBUD,
            party_id=resolved_party_id,
            buyer_name=resolved_name,
            issue_date=current_day,
            valid_until=valid_until,
            intro_text=quote_req.intro_text,
            lines=[
                QuoteLineInput(
                    description=ln.description,
                    quantity=ln.quantity,
                    unit_price=ln.unit_price,
                    tax_code=ln.tax_code,
                    unit=ln.unit,
                )
                for ln in quote_req.lines
            ],
            created_by_user_id=user.id,
            today=current_day,
        )
        result_kind = "tilbud_utkast"
        result_id = quote.id
        result_label = f"Tilbud {quote.quote_number} til {quote.buyer_name}"
        result_url = f"/tilbud/#tilbud-{quote.id}"
        summary = f"Opprettet tilbudsutkast {quote.quote_number} til {quote.buyer_name}."

    elif resolved_type is ChatActionType.UTKAST_MANUELT_BILAG:
        try:
            mv_req = ManualVoucherActionPayload.model_validate(resolved_payload)
        except ValidationError as error:
            raise InvalidChatActionError(f"ugyldig manuelt bilag-forslag: {error}") from error
        # Explicitly enforce period lock before posting.
        await period_locks.require_period_open(db, company=company, on=mv_req.occurred_on)
        voucher_input = manuelt_bilag_service.VoucherInput(
            occurred_on=mv_req.occurred_on,
            description=mv_req.description,
            explanation=mv_req.explanation,
            lines=[
                manuelt_bilag_service.LineInput(
                    account_number=ln.account_number,
                    debit=ln.debit,
                    credit=ln.credit,
                    description=ln.description,
                    party_pk=ln.party_id,
                    tax_code=ln.tax_code,
                )
                for ln in mv_req.lines
            ],
        )
        tx = await manuelt_bilag_service.post_voucher(
            db,
            company=company,
            entry=voucher_input,
            today=current_day,
            created_by_user_id=user.id,
        )
        if agent_key_id is not None:
            tx.created_via_agent_key_id = agent_key_id
            await db.flush()
        result_kind = "manuelt_bilag"
        result_id = tx.id
        result_label = f"Manuelt bilag {tx.transaction_id}"
        result_url = f"/manuelt-bilag/#bilag-{tx.id}"
        summary = f"Bokførte manuelt bilag {tx.transaction_id} ({mv_req.description})."

    elif resolved_type is ChatActionType.UTKAST_KONTANTSTROM:
        try:
            cf_req = CashFlowActionPayload.model_validate(resolved_payload)
        except ValidationError as error:
            raise InvalidChatActionError(f"ugyldig kontantstrøm-forslag: {error}") from error
        await period_locks.require_period_open(db, company=company, on=cf_req.occurred_on)
        method = PaymentMethod.KONTANT if cf_req.payment_method == "kontant" else PaymentMethod.BANK
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=cf_req.type_code,
            occurred_on=cf_req.occurred_on,
            gross_amount=cf_req.gross_amount,
            description=cf_req.description,
            tax_code=cf_req.tax_code,
            payment_method=method,
            party_pk=cf_req.party_id,
            created_by_user_id=user.id,
        )
        if agent_key_id is not None:
            tx.created_via_agent_key_id = agent_key_id
            await db.flush()
        result_kind = "kontantstrom"
        result_id = tx.id
        result_label = f"Bilag {tx.transaction_id}"
        result_url = f"/kontantstrom/#bilag-{tx.id}"
        summary = (
            f"Bokførte bilag {tx.transaction_id} ({cf_req.description}, "
            f"{_kr(cf_req.gross_amount)} kr)."
        )

    else:
        raise InvalidChatActionError("denne handlingstypen støttes ikke i regnskapschat")

    now = utc_now()
    if record is None:
        record = KiChatActionRecord(
            company_id=company.id,
            thread_id=thread.id,
            message_id=None,
            action_type=resolved_type.value,
            title=result_label[:200],
            summary=summary[:500],
            payload_json=resolved_payload,
            warnings_json=[],
            status=ChatActionStatus.UTFORT.value,
            result_kind=result_kind,
            result_id=result_id,
            result_label=result_label[:200],
            result_url=result_url,
            executed_by_user_id=user.id,
            created_at=now,
            executed_at=now,
        )
        db.add(record)
    else:
        record.status = ChatActionStatus.UTFORT.value
        record.result_kind = result_kind
        record.result_id = result_id
        record.result_label = result_label[:200]
        record.result_url = result_url
        record.executed_by_user_id = user.id
        record.executed_at = now
    thread.updated_at = now
    await db.flush()

    logger.info(
        "Executed KI chat action %s (%s) in company %s thread %s -> %s #%s",
        record.id,
        resolved_type.value,
        company.id,
        thread.id,
        result_kind,
        result_id,
    )
    return ChatActionExecutionResult(
        action_id=record.id,
        action_type=resolved_type,
        result_kind=result_kind,
        result_id=result_id,
        result_label=result_label,
        result_url=result_url,
        summary=summary,
    )
