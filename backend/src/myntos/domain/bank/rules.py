"""Per-company bank rules and posting suggestions (bankregler).

Bank rules let a company define safe, deterministic matching patterns for
recurring bank statement lines such as bank fees, interest, or routine
subscriptions. When unmatched bank lines are listed, active rules are evaluated
in ascending priority order and attach a ``RuleSuggestion`` whenever no
existing voucher suggestion or open customer/supplier invoice match already
explains the line.

**Never auto-posted on import.** Rules propose; a person (or an agent with
explicit confirmation and the ``post`` scope) confirms posting one line or an
explicit batch of reviewed lines. Posting goes through
:func:`myntos.domain.ledger.service.record_cash_flow`, so period locks, closed
years, VAT registration dates, segment checks, and immutable vouchers apply
identically to manual entry.

**No regular expressions.** ``match_text`` and ``match_counterparty`` use plain
case-insensitive substring checks so untrusted text from a bank statement can
never trigger catastrophic backtracking.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank import matching
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    BankRuleNotFoundError,
    BankRuleNotMatchedError,
    DuplicateBankRuleError,
    InvalidBankRuleError,
)
from myntos.domain.bank.models import BankRule, BankStatementLine
from myntos.domain.bank.service._booking_guards import _assert_no_duplicate_obligation_payment
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger import cashflow, dimensions, landbruk, parties
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowDirection
from myntos.domain.ledger.chart import NO_VAT_CODE, PAYABLES_ACCOUNT, RECEIVABLES_ACCOUNT
from myntos.domain.ledger.errors import CashFlowTypeNotAllowedError
from myntos.domain.ledger.models import Company, PartyType, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod

MAX_PRIORITY = 100_000
MAX_BATCH_APPLY = 100
_DESCRIPTION_LENGTH = 255


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


class RuleDirection(enum.StrEnum):
    """Which direction of bank movements a rule applies to."""

    INN = "inn"
    UT = "ut"
    BEGGE = "begge"


@dataclass(frozen=True)
class StarterRuleTemplate:
    """One built-in rule template a company can add with one click."""

    code: str
    name: str
    priority: int
    direction: RuleDirection
    match_text: str
    type_code: str
    description_template: str


#: Common Norwegian bank-line patterns every company encounters monthly.
#: Never added silently: a member opts in with ``POST .../bank/regler/standard``.
STARTER_RULE_TEMPLATES: tuple[StarterRuleTemplate, ...] = (
    StarterRuleTemplate(
        code="bankgebyr",
        name="Bankgebyr",
        priority=10,
        direction=RuleDirection.UT,
        match_text="gebyr",
        type_code="bankgebyr",
        description_template="Bankgebyr",
    ),
    StarterRuleTemplate(
        code="kontohold",
        name="Kontohold",
        priority=20,
        direction=RuleDirection.UT,
        match_text="kontohold",
        type_code="bankgebyr",
        description_template="Kontohold",
    ),
    StarterRuleTemplate(
        code="renteinntekt",
        name="Renteinntekt",
        priority=30,
        direction=RuleDirection.INN,
        match_text="rente",
        type_code="renteinntekt",
        description_template="Renteinntekt",
    ),
    StarterRuleTemplate(
        code="rentekostnad",
        name="Rentekostnad",
        priority=40,
        direction=RuleDirection.UT,
        match_text="rente",
        type_code="rentekostnad",
        description_template="Rentekostnad",
    ),
)


@dataclass(frozen=True)
class RuleSuggestion:
    """A posting proposal produced by matching an active company bank rule."""

    rule_id: int
    rule_name: str
    type_code: str
    type_label: str
    tax_code: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: tuple[int, ...]
    description: str


def _clean_optional_text(value: str | None, *, max_length: int, label: str) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\x00", "").strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise InvalidBankRuleError(f"{label} kan ha høyst {max_length} tegn")
    return cleaned


def _check_optional_amount(value: Decimal | None, *, label: str) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidBankRuleError(f"{label} må være et desimaltall")
    exponent = value.as_tuple().exponent
    if not value.is_finite() or not isinstance(exponent, int) or exponent < -2:
        raise InvalidBankRuleError(f"{label} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidBankRuleError(f"{label} kan ikke være negativt")
    if abs(value.adjusted()) > 15:
        raise InvalidBankRuleError(f"{label} er for stort")
    try:
        return value.quantize(Decimal("0.01"))
    except InvalidOperation as error:
        raise InvalidBankRuleError(f"{label} er for stort") from error


def _dedupe_ids(ids: Sequence[int]) -> list[int]:
    return list(dict.fromkeys(int(item) for item in ids))


def _line_haystack(line: matching.LineFacts) -> str:
    """Combined searchable bank text (remittance + counterparty + additional info)."""
    return " ".join(
        part for part in (line.remittance, line.counterparty_name, line.additional_info) if part
    )


def render_description(
    template: str | None, line: matching.LineFacts, *, fallback_name: str
) -> str:
    """Render the voucher description proposed for ``line`` without ``str.format``.

    Using explicit ``str.replace`` prevents untrusted bank text containing
    braces from causing formatting exceptions or format-string injection.
    """
    bank_text = (line.remittance or line.additional_info or "").strip()
    counterparty = (line.counterparty_name or "").strip()
    if template:
        rendered = (
            template.replace("{motpart}", counterparty)
            .replace("{tekst}", bank_text)
            .replace("{dato}", line.booking_date.strftime("%d.%m.%Y"))
            .replace("{belop}", _kroner(line.amount))
        )
        cleaned = " ".join(rendered.split())
        if cleaned:
            return cleaned[:_DESCRIPTION_LENGTH]
    parts = [part for part in (counterparty, bank_text) if part]
    fallback = " - ".join(parts) if parts else fallback_name
    return fallback[:_DESCRIPTION_LENGTH]


def rule_matches(
    rule: BankRule,
    line: matching.LineFacts,
    *,
    enabled_segments: frozenset[str] | None = None,
    organisation_form: str | None = None,
) -> bool:
    """Pure, regex-free check whether ``rule`` matches ``line`` and can book it."""
    if not rule.active:
        return False
    if rule.direction not in {RuleDirection.BEGGE.value, line.direction.value}:
        return False
    entry_type = CASH_FLOW_TYPES.get(rule.type_code)
    if entry_type is None or entry_type.direction is not line.direction:
        return False
    if (
        entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
        and not cashflow.allows_private_withdrawal(organisation_form)
    ):
        return False
    if (
        enabled_segments is not None
        and entry_type.segment is not None
        and entry_type.segment not in enabled_segments
    ):
        return False
    if rule.min_amount is not None and line.amount < rule.min_amount:
        return False
    if rule.max_amount is not None and line.amount > rule.max_amount:
        return False
    if rule.match_text and rule.match_text.casefold() not in _line_haystack(line).casefold():
        return False
    return not (
        rule.match_counterparty
        and rule.match_counterparty.casefold() not in (line.counterparty_name or "").casefold()
    )


def build_suggestion(rule: BankRule, line: matching.LineFacts) -> RuleSuggestion:
    """Convert a matched rule and line into a concrete posting proposal.

    A rule without an explicit ``tax_code`` defaults safely to ``0`` (no VAT
    deduction) because a bank statement line alone is not a VAT receipt
    (merverdiavgiftsloven § 15-10).
    """
    entry_type = CASH_FLOW_TYPES[rule.type_code]
    party = rule.__dict__.get("party")
    return RuleSuggestion(
        rule_id=rule.id,
        rule_name=rule.name,
        type_code=rule.type_code,
        type_label=entry_type.label,
        tax_code=rule.tax_code if rule.tax_code is not None else NO_VAT_CODE,
        party_id=rule.party_id,
        party_name=party.name if party is not None else None,
        dimension_value_ids=tuple(int(v) for v in (rule.dimension_value_ids or ())),
        description=render_description(rule.description_template, line, fallback_name=rule.name),
    )


def evaluate_line(
    line: matching.LineFacts,
    rules: Sequence[BankRule],
    *,
    enabled_segments: frozenset[str] | None = None,
    organisation_form: str | None = None,
) -> RuleSuggestion | None:
    """Return the first active matching rule in priority order, or ``None``."""
    for rule in rules:
        if rule_matches(
            rule,
            line,
            enabled_segments=enabled_segments,
            organisation_form=organisation_form,
        ):
            return build_suggestion(rule, line)
    return None


@dataclass(frozen=True)
class _ValidatedRule:
    name: str
    priority: int
    direction: str
    match_text: str | None
    match_counterparty: str | None
    min_amount: Decimal | None
    max_amount: Decimal | None
    type_code: str
    tax_code: str | None
    party_id: int | None
    dimension_value_ids: list[int]
    description_template: str | None


async def _validate_rule_fields(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    priority: int,
    direction: RuleDirection,
    match_text: str | None,
    match_counterparty: str | None,
    min_amount: Decimal | None,
    max_amount: Decimal | None,
    type_code: str,
    tax_code: str | None,
    party_pk: int | None,
    dimension_value_ids: Sequence[int],
    description_template: str | None,
) -> _ValidatedRule:
    cleaned_name = name.replace("\x00", "").strip()
    if not cleaned_name:
        raise InvalidBankRuleError("regelen må ha et navn")
    if len(cleaned_name) > 120:
        raise InvalidBankRuleError("regelnavnet kan ha høyst 120 tegn")
    if priority < 0 or priority > MAX_PRIORITY:
        raise InvalidBankRuleError(f"prioriteten må være mellom 0 og {MAX_PRIORITY}")

    cleaned_text = _clean_optional_text(match_text, max_length=200, label="søketeksten")
    cleaned_counterparty = _clean_optional_text(
        match_counterparty, max_length=200, label="motpartsfilteret"
    )
    if cleaned_text is None and cleaned_counterparty is None:
        raise InvalidBankRuleError(
            "regelen må ha minst ett tekstfilter (søketekst eller motpart), så den ikke "
            "foreslår den samme kategorien på alle banklinjer"
        )

    checked_min = _check_optional_amount(min_amount, label="minstebeløp")
    checked_max = _check_optional_amount(max_amount, label="maksbeløp")
    if checked_min is not None and checked_max is not None and checked_max < checked_min:
        raise InvalidBankRuleError("maksbeløpet kan ikke være lavere enn minstebeløpet")

    entry_type = cashflow.get_type(type_code)
    landbruk.require_segment(company, entry_type.segment)
    if (
        entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
        and not cashflow.allows_private_withdrawal(company.organisation_form)
    ):
        raise CashFlowTypeNotAllowedError(
            cashflow.private_withdrawal_refusal_message(company.organisation_form)
        )
    if direction is not RuleDirection.BEGGE and direction.value != entry_type.direction.value:
        way = "penger inn" if entry_type.direction is CashFlowDirection.INN else "penger ut"
        raise InvalidBankRuleError(
            f"kategorien «{entry_type.label}» gjelder {way}, og stemmer ikke med retningen "
            f"«{direction.value}»"
        )

    cleaned_tax = _clean_optional_text(tax_code, max_length=32, label="mva-koden")
    if cleaned_tax is not None:
        await ledger_service._resolve_tax_code(db, company, cleaned_tax)
        if cashflow.is_subledger_settlement(entry_type) and cleaned_tax != NO_VAT_CODE:
            raise InvalidBankRuleError(
                "oppgjør mot kundefordringer (1500) eller leverandørgjeld (2400) føres alltid "
                "uten mva (kode 0)"
            )

    if cashflow.is_subledger_settlement(entry_type) and party_pk is None:
        if entry_type.account_number == RECEIVABLES_ACCOUNT:
            raise InvalidBankRuleError(
                "en bankregel for kundefordringer (1500) må ha en valgt kunde"
            )
        raise InvalidBankRuleError(
            "en bankregel for leverandørgjeld (2400) må ha en valgt leverandør"
        )

    if party_pk is not None:
        party = await parties.get_party(db, company=company, party_pk=party_pk)
        if (
            entry_type.account_number == RECEIVABLES_ACCOUNT
            and party.party_type is not PartyType.KUNDE
        ):
            raise InvalidBankRuleError(
                f"{party.name} er ikke en kunde på konto {RECEIVABLES_ACCOUNT}. "
                "Velg en kunde for å gjøre opp en kundefordring"
            )
        if (
            entry_type.account_number == PAYABLES_ACCOUNT
            and party.party_type is not PartyType.LEVERANDOR
        ):
            raise InvalidBankRuleError(
                f"{party.name} er ikke en leverandør på konto {PAYABLES_ACCOUNT}. "
                "Velg en leverandør for å gjøre opp leverandørgjeld"
            )

    deduped_dims = _dedupe_ids(dimension_value_ids)
    if len(deduped_dims) > 9:
        raise InvalidBankRuleError("en bankregel kan ha høyst ni dimensjonsverdier")
    if deduped_dims:
        await dimensions.resolve(db, company=company, value_ids=deduped_dims)

    cleaned_desc = _clean_optional_text(
        description_template, max_length=_DESCRIPTION_LENGTH, label="beskrivelsesmalen"
    )
    return _ValidatedRule(
        name=cleaned_name,
        priority=priority,
        direction=direction.value,
        match_text=cleaned_text,
        match_counterparty=cleaned_counterparty,
        min_amount=checked_min,
        max_amount=checked_max,
        type_code=entry_type.code,
        tax_code=cleaned_tax,
        party_id=party_pk,
        dimension_value_ids=deduped_dims,
        description_template=cleaned_desc,
    )


async def list_rules(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[BankRule]:
    """All bank rules for ``company``, ordered by priority ascending then id."""
    query = (
        select(BankRule)
        .where(BankRule.company_id == company.id)
        .options(selectinload(BankRule.party))
        .order_by(BankRule.priority.asc(), BankRule.id.asc())
    )
    if active_only:
        query = query.where(BankRule.active.is_(True))
    return list(await db.scalars(query))


async def get_rule(db: AsyncSession, *, company: Company, rule_pk: int) -> BankRule:
    """One bank rule belonging to ``company``, or :class:`BankRuleNotFoundError`."""
    if rule_pk < 1 or rule_pk > _MAX_PG_INT32:
        raise BankRuleNotFoundError("finner ikke bankregelen")
    rule = await db.scalar(
        select(BankRule)
        .where(BankRule.id == rule_pk, BankRule.company_id == company.id)
        .options(selectinload(BankRule.party))
    )
    if rule is None:
        raise BankRuleNotFoundError("finner ikke bankregelen")
    return rule


def _rule_filter_key(
    *,
    direction: str,
    match_text: str | None,
    match_counterparty: str | None,
    min_amount: Decimal | None,
    max_amount: Decimal | None,
) -> tuple[str, str, str, Decimal | None, Decimal | None]:
    return (
        direction,
        (match_text or "").casefold(),
        (match_counterparty or "").casefold(),
        min_amount,
        max_amount,
    )


async def _assert_no_duplicate_rule(
    db: AsyncSession,
    *,
    company: Company,
    direction: str,
    match_text: str | None,
    match_counterparty: str | None,
    min_amount: Decimal | None,
    max_amount: Decimal | None,
    type_code: str,
    active: bool,
    exclude_rule_pk: int | None = None,
) -> None:
    """Refuse saving a duplicate bank rule with identical match criteria on ``company``."""
    target_key = _rule_filter_key(
        direction=direction,
        match_text=match_text,
        match_counterparty=match_counterparty,
        min_amount=min_amount,
        max_amount=max_amount,
    )
    existing_rules = await list_rules(db, company=company)
    for existing in existing_rules:
        if exclude_rule_pk is not None and existing.id == exclude_rule_pk:
            continue
        existing_key = _rule_filter_key(
            direction=existing.direction,
            match_text=existing.match_text,
            match_counterparty=existing.match_counterparty,
            min_amount=existing.min_amount,
            max_amount=existing.max_amount,
        )
        if existing_key != target_key:
            continue
        if existing.type_code == type_code or (active and existing.active):
            raise DuplicateBankRuleError(
                f"det finnes allerede en bankregel («{existing.name}») med de samme treffkriteriene"
            )


async def create_rule(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    priority: int = 100,
    direction: RuleDirection,
    match_text: str | None = None,
    match_counterparty: str | None = None,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
    type_code: str,
    tax_code: str | None = None,
    party_pk: int | None = None,
    dimension_value_ids: Sequence[int] = (),
    description_template: str | None = None,
    active: bool = True,
    created_by_user_id: int | None = None,
) -> BankRule:
    """Create a per-company bank rule after validating every reference in ``company``."""
    v = await _validate_rule_fields(
        db,
        company=company,
        name=name,
        priority=priority,
        direction=direction,
        match_text=match_text,
        match_counterparty=match_counterparty,
        min_amount=min_amount,
        max_amount=max_amount,
        type_code=type_code,
        tax_code=tax_code,
        party_pk=party_pk,
        dimension_value_ids=dimension_value_ids,
        description_template=description_template,
    )
    await _assert_no_duplicate_rule(
        db,
        company=company,
        direction=v.direction,
        match_text=v.match_text,
        match_counterparty=v.match_counterparty,
        min_amount=v.min_amount,
        max_amount=v.max_amount,
        type_code=v.type_code,
        active=active,
    )
    rule = BankRule(
        company_id=company.id,
        name=v.name,
        priority=v.priority,
        direction=v.direction,
        match_text=v.match_text,
        match_counterparty=v.match_counterparty,
        min_amount=v.min_amount,
        max_amount=v.max_amount,
        type_code=v.type_code,
        tax_code=v.tax_code,
        party_id=v.party_id,
        dimension_value_ids=v.dimension_value_ids,
        description_template=v.description_template,
        active=active,
        created_by_user_id=created_by_user_id,
    )
    db.add(rule)
    await db.flush()
    return await get_rule(db, company=company, rule_pk=rule.id)


async def update_rule(
    db: AsyncSession,
    *,
    company: Company,
    rule_pk: int,
    name: str | _UnsetType = UNSET,
    priority: int | _UnsetType = UNSET,
    direction: RuleDirection | _UnsetType = UNSET,
    match_text: str | _UnsetType | None = UNSET,
    match_counterparty: str | _UnsetType | None = UNSET,
    min_amount: Decimal | _UnsetType | None = UNSET,
    max_amount: Decimal | _UnsetType | None = UNSET,
    type_code: str | _UnsetType = UNSET,
    tax_code: str | _UnsetType | None = UNSET,
    party_pk: int | _UnsetType | None = UNSET,
    dimension_value_ids: Sequence[int] | _UnsetType = UNSET,
    description_template: str | _UnsetType | None = UNSET,
    active: bool | _UnsetType = UNSET,
) -> BankRule:
    """Update a bank rule in place. Omitted fields keep their current value."""
    rule = await get_rule(db, company=company, rule_pk=rule_pk)
    v = await _validate_rule_fields(
        db,
        company=company,
        name=rule.name if isinstance(name, _UnsetType) else name,
        priority=rule.priority if isinstance(priority, _UnsetType) else priority,
        direction=(
            RuleDirection(rule.direction) if isinstance(direction, _UnsetType) else direction
        ),
        match_text=rule.match_text if isinstance(match_text, _UnsetType) else match_text,
        match_counterparty=(
            rule.match_counterparty
            if isinstance(match_counterparty, _UnsetType)
            else match_counterparty
        ),
        min_amount=rule.min_amount if isinstance(min_amount, _UnsetType) else min_amount,
        max_amount=rule.max_amount if isinstance(max_amount, _UnsetType) else max_amount,
        type_code=rule.type_code if isinstance(type_code, _UnsetType) else type_code,
        tax_code=rule.tax_code if isinstance(tax_code, _UnsetType) else tax_code,
        party_pk=rule.party_id if isinstance(party_pk, _UnsetType) else party_pk,
        dimension_value_ids=(
            rule.dimension_value_ids
            if isinstance(dimension_value_ids, _UnsetType)
            else dimension_value_ids
        ),
        description_template=(
            rule.description_template
            if isinstance(description_template, _UnsetType)
            else description_template
        ),
    )
    next_active = rule.active if isinstance(active, _UnsetType) else active
    await _assert_no_duplicate_rule(
        db,
        company=company,
        direction=v.direction,
        match_text=v.match_text,
        match_counterparty=v.match_counterparty,
        min_amount=v.min_amount,
        max_amount=v.max_amount,
        type_code=v.type_code,
        active=next_active,
        exclude_rule_pk=rule.id,
    )
    rule.name = v.name
    rule.priority = v.priority
    rule.direction = v.direction
    rule.match_text = v.match_text
    rule.match_counterparty = v.match_counterparty
    rule.min_amount = v.min_amount
    rule.max_amount = v.max_amount
    rule.type_code = v.type_code
    rule.tax_code = v.tax_code
    rule.party_id = v.party_id
    rule.dimension_value_ids = v.dimension_value_ids
    rule.description_template = v.description_template
    rule.active = next_active
    await db.flush()
    return await get_rule(db, company=company, rule_pk=rule.id)


async def delete_rule(db: AsyncSession, *, company: Company, rule_pk: int) -> None:
    """Delete a bank rule. Existing vouchers posted from it are untouched."""
    rule = await get_rule(db, company=company, rule_pk=rule_pk)
    await db.delete(rule)
    await db.flush()


async def install_starter_rules(
    db: AsyncSession,
    *,
    company: Company,
    created_by_user_id: int | None = None,
) -> tuple[list[BankRule], int]:
    """Add built-in starter rules (bank fee, interest) idempotently.

    Skips any template whose ``(type_code, direction, match_text)`` already
    exists on the company, so pressing the button twice never creates duplicates.
    """
    existing = await list_rules(db, company=company)
    seen = {
        (rule.type_code, rule.direction, (rule.match_text or "").casefold()) for rule in existing
    }
    created: list[BankRule] = []
    skipped = 0
    for template in STARTER_RULE_TEMPLATES:
        key = (template.type_code, template.direction.value, template.match_text.casefold())
        if key in seen:
            skipped += 1
            continue
        try:
            rule = await create_rule(
                db,
                company=company,
                name=template.name,
                priority=template.priority,
                direction=template.direction,
                match_text=template.match_text,
                type_code=template.type_code,
                description_template=template.description_template,
                active=True,
                created_by_user_id=created_by_user_id,
            )
        except DuplicateBankRuleError:
            skipped += 1
            continue
        created.append(rule)
        seen.add(key)
    return created, skipped


def _has_stronger_match(
    line: BankStatementLine,
    *,
    voucher_suggestions: Mapping[int, Sequence[matching.Suggestion]],
    invoices: Mapping[str, bank_service.InvoiceHint],
    supplier_suggestions: Mapping[int, Sequence[matching.SupplierInvoiceSuggestion]],
    ehf_suggestions: Mapping[int, Sequence[matching.IncomingEhfSuggestion]] | None = None,
    mail_suggestions: Mapping[int, Sequence[matching.IncomingMailSuggestion]] | None = None,
    transfer_line_ids: set[int] | frozenset[int] | None = None,
    subledger_line_ids: set[int] | frozenset[int] | None = None,
) -> bool:
    """True when a voucher, open invoice, IB subledger, transfer, or Mottatt outranks rules."""
    if transfer_line_ids and line.id in transfer_line_ids:
        return True
    if subledger_line_ids and line.id in subledger_line_ids:
        return True
    if voucher_suggestions.get(line.id):
        return True
    if supplier_suggestions.get(line.id):
        return True
    if ehf_suggestions and ehf_suggestions.get(line.id):
        return True
    if mail_suggestions and any(s.strong for s in mail_suggestions.get(line.id, ())):
        return True
    if line.direction is CashFlowDirection.INN and line.kid:
        hint = invoices.get(line.kid)
        if hint is not None and hint.state in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            return True
    return False


async def suggest_rules(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    voucher_suggestions: Mapping[int, Sequence[matching.Suggestion]],
    invoices: Mapping[str, bank_service.InvoiceHint],
    supplier_suggestions: Mapping[int, Sequence[matching.SupplierInvoiceSuggestion]],
    ehf_suggestions: Mapping[int, Sequence[matching.IncomingEhfSuggestion]] | None = None,
    mail_suggestions: Mapping[int, Sequence[matching.IncomingMailSuggestion]] | None = None,
    transfer_line_ids: set[int] | frozenset[int] | None = None,
    subledger_line_ids: set[int] | frozenset[int] | None = None,
) -> dict[int, RuleSuggestion]:
    """Evaluate active rules for unmatched lines with no existing voucher/invoice/Mottatt match."""
    eligible = [
        line
        for line in lines
        if not line.is_matched
        and not _has_stronger_match(
            line,
            voucher_suggestions=voucher_suggestions,
            invoices=invoices,
            supplier_suggestions=supplier_suggestions,
            ehf_suggestions=ehf_suggestions,
            mail_suggestions=mail_suggestions,
            transfer_line_ids=transfer_line_ids,
            subledger_line_ids=subledger_line_ids,
        )
    ]
    if not eligible:
        return {}
    active_rules = await list_rules(db, company=company, active_only=True)
    if not active_rules:
        return {}
    enabled_segments = landbruk.segments_for(company)
    found: dict[int, RuleSuggestion] = {}
    for line in eligible:
        suggestion = evaluate_line(
            bank_service.facts(line),
            active_rules,
            enabled_segments=enabled_segments,
            organisation_form=company.organisation_form,
        )
        if suggestion is not None:
            found[line.id] = suggestion
    return found


async def apply_rule_to_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    rule_pk: int | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    created_by_user_id: int | None = None,
    _prelocked_psd2: Sequence[object] | None = None,
) -> tuple[BankStatementLine, BankRule, Transaction]:
    """Post a voucher for ``line_pk`` using a matching bank rule and reconcile atomically.

    When ``rule_pk`` is supplied, it is looked up under ``company`` before
    judging the line's state so a sibling company's rule id always answers 404.
    When ``rule_pk`` is omitted, the highest-priority active rule matching the
    line is selected.
    """
    from myntos.domain.bank.payment_models import BankPaymentInstruction

    line = await bank_service.get_line(db, company=company, line_pk=line_pk, for_update=True)
    chosen_rule: BankRule | None = None
    if rule_pk is not None:
        chosen_rule = await get_rule(db, company=company, rule_pk=rule_pk)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    locked_psd2: list[BankPaymentInstruction] = (
        [row for row in _prelocked_psd2 if isinstance(row, BankPaymentInstruction)]
        if _prelocked_psd2 is not None
        else await bank_service._lock_matching_psd2_instructions(db, company=company, line=line)
    )

    line_facts = bank_service.facts(line)
    enabled_segments = landbruk.segments_for(company)
    if chosen_rule is None:
        active_rules = await list_rules(db, company=company, active_only=True)
        chosen_rule = next(
            (
                candidate
                for candidate in active_rules
                if rule_matches(
                    candidate,
                    line_facts,
                    enabled_segments=enabled_segments,
                    organisation_form=company.organisation_form,
                )
            ),
            None,
        )
        if chosen_rule is None:
            raise BankRuleNotMatchedError("ingen aktiv bankregel passer denne banklinjen")
    else:
        if not chosen_rule.active:
            raise BankRuleNotMatchedError(f"bankregelen «{chosen_rule.name}» er deaktivert")
        if not rule_matches(
            chosen_rule,
            line_facts,
            enabled_segments=enabled_segments,
            organisation_form=company.organisation_form,
        ):
            raise BankRuleNotMatchedError(
                f"bankregelen «{chosen_rule.name}» passer ikke denne banklinjen"
            )

    final_description = (description or "").replace("\x00", "").strip() or render_description(
        chosen_rule.description_template, line_facts, fallback_name=chosen_rule.name
    )
    # Safe statutory default (mval. § 15-10): a bank rule without an explicit
    # VAT code books with code "0" (no input VAT deduction) rather than letting
    # a cost category's 25 % default deduct VAT without a receipt.
    final_tax_code = (
        tax_code
        if tax_code is not None
        else (chosen_rule.tax_code if chosen_rule.tax_code is not None else NO_VAT_CODE)
    )

    payment_account_number = await bank_service._payment_account_for_line(db, line)
    await _assert_no_duplicate_obligation_payment(
        db,
        company=company,
        line=line,
        type_code=chosen_rule.type_code,
        payment_account_number=payment_account_number,
    )
    transaction = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=chosen_rule.type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=final_description[:_DESCRIPTION_LENGTH],
        tax_code=final_tax_code,
        payment_method=PaymentMethod.BANK,
        payment_account_number=payment_account_number,
        party_pk=chosen_rule.party_id,
        dimension_value_ids=tuple(int(v) for v in (chosen_rule.dimension_value_ids or ())),
        created_by_user_id=created_by_user_id,
    )
    await bank_service._link(
        db, line, transaction, kind=bank_service.MATCH_CREATED, user_id=created_by_user_id
    )
    await bank_service._mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=line,
        transaction=transaction,
        locked_instructions=locked_psd2,
    )
    return line, chosen_rule, transaction


async def apply_rules_batch(
    db: AsyncSession,
    *,
    company: Company,
    items: Sequence[tuple[int, int, str | None]],
    created_by_user_id: int | None = None,
) -> list[BankStatementLine]:
    """Atomically book an explicitly confirmed list of ``(line_id, rule_id, description)`` pairs."""
    if not items:
        raise InvalidBankRuleError("velg minst en banklinje som skal bokføres")
    if len(items) > MAX_BATCH_APPLY:
        raise InvalidBankRuleError(
            f"du kan bokføre høyst {MAX_BATCH_APPLY} banklinjer per forsendelse"
        )
    seen_lines: set[int] = set()
    for line_pk, _, _ in items:
        if line_pk in seen_lines:
            raise InvalidBankRuleError("samme banklinje kan ikke være med to ganger i samme liste")
        seen_lines.add(line_pk)

    # Pre-lock all target BankStatementLine rows and their matching Completed
    # PSD2 instructions in ascending ID order BEFORE item 1 acquires Journal(KASSE)
    # so concurrent batch/single bookings never AB-BA deadlock on (Journal, BankLine).
    if any(pk < 1 or pk > _MAX_PG_INT32 for pk in seen_lines):
        raise BankLineNotFoundError("finner ikke banklinjen")
    wanted_rule_ids = sorted({rule_pk for _, rule_pk, _ in items})
    if any(pk < 1 or pk > _MAX_PG_INT32 for pk in wanted_rule_ids):
        raise BankRuleNotFoundError("finner ikke bankregelen")
    locked_lines = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.id.in_(sorted(seen_lines)),
            )
            .order_by(BankStatementLine.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    # Verify every referenced bank line and rule belongs to ``company`` BEFORE
    # checking period locks or closed years so any foreign ID always answers 404.
    if len(locked_lines) != len(seen_lines):
        raise BankLineNotFoundError("finner ikke banklinjen")
    found_rule_ids = set(
        await db.scalars(
            select(BankRule.id).where(
                BankRule.company_id == company.id,
                BankRule.id.in_(wanted_rule_ids),
            )
        )
    )
    if len(found_rule_ids) != len(wanted_rule_ids):
        raise BankRuleNotFoundError("finner ikke bankregelen")

    prelocked_psd2 = await bank_service._lock_matching_psd2_instructions_for_lines(
        db, company=company, lines=locked_lines
    )
    # Pre-lock all distinct FinancialYear rows in ascending (year, date) order
    # BEFORE item 1 acquires Journal(KASSE) FOR UPDATE.
    for booking_day in sorted({ln.booking_date for ln in locked_lines}):
        await ledger_service.ensure_financial_year(db, company, booking_day.year, on=booking_day)

    booked: list[BankStatementLine] = []
    for line_pk, rule_pk, description in items:
        line, _, _ = await apply_rule_to_line(
            db,
            company=company,
            line_pk=line_pk,
            rule_pk=rule_pk,
            description=description,
            created_by_user_id=created_by_user_id,
            _prelocked_psd2=prelocked_psd2.get(line_pk, ()),
        )
        booked.append(line)
    return booked
