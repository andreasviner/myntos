"""Autopost settings CRUD, supplier/EHF coding rules CRUD, and deterministic rule matcher."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.core.clock import utc_now
from myntos.domain.ledger import dimensions, kontoplan
from myntos.domain.ledger.models import Account, AccountType, Company, TaxCode
from myntos.domain.ledger.posting import ORE, quantize_money
from myntos.domain.mottak.autopost_models import (
    AutopostCodingSource,
    AutopostSettings,
    SupplierCodingRule,
)
from myntos.domain.mva.codes import CodeKind, kind_of

from .types import (
    _CONF_SCALE,
    _MAX_AUTO_AMOUNT_CEIL,
    _MAX_CONFIDENCE_CEIL,
    _MIN_CONFIDENCE_FLOOR,
    AutopostRuleNotFoundError,
    CodedLineProposal,
    CodingMatchResult,
    IncomingLineForCoding,
    InvalidAutopostRuleError,
    InvalidAutopostSettingsError,
    _clean_orgnr_for_match,
    _normalise_orgnr_optional,
)

# --- Settings CRUD -------------------------------------------------------------------


def _validate_max_amount(
    amount: Decimal,
    *,
    error_cls: type[Exception],
    message: str,
) -> Decimal:
    """Validate and quantize a positive NOK ceiling without allowing sub-øre rounding to 0.00."""
    if not amount.is_finite() or not (ORE <= amount <= _MAX_AUTO_AMOUNT_CEIL):
        raise error_cls(message)
    quantized = quantize_money(amount)
    if quantized < ORE or quantized > _MAX_AUTO_AMOUNT_CEIL:
        raise error_cls(message)
    return quantized


def _default_settings(company_id: int) -> AutopostSettings:
    return AutopostSettings(
        company_id=company_id,
        enabled=False,
        min_confidence=Decimal("0.920"),
        max_auto_amount_nok=Decimal("25000.00"),
        require_supplier_rule=True,
        require_vat_registered_supplier=True,
        book_as_supplier_invoice=True,
        updated_by_user_id=None,
        updated_at=utc_now(),
    )


async def get_settings(db: AsyncSession, *, company: Company) -> AutopostSettings:
    """Return the company's autopost settings, or safe opt-out defaults if never configured."""
    row = await db.scalar(select(AutopostSettings).where(AutopostSettings.company_id == company.id))
    if row is not None:
        return row
    return _default_settings(company.id)


async def update_settings(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    enabled: bool | None = None,
    min_confidence: Decimal | None = None,
    max_auto_amount_nok: Decimal | None = None,
    require_supplier_rule: bool | None = None,
    require_vat_registered_supplier: bool | None = None,
    book_as_supplier_invoice: bool | None = None,
) -> AutopostSettings:
    """Create or update opt-in automatic posting settings for ``company``."""
    if min_confidence is not None:
        if not min_confidence.is_finite() or not (
            _MIN_CONFIDENCE_FLOOR <= min_confidence <= _MAX_CONFIDENCE_CEIL
        ):
            raise InvalidAutopostSettingsError(
                "minste sikkerhetsgrad må være mellom 0.500 (50 %) og 1.000 (100 %)"
            )
        min_confidence = min_confidence.quantize(_CONF_SCALE, rounding=ROUND_HALF_UP)

    if max_auto_amount_nok is not None:
        max_auto_amount_nok = _validate_max_amount(
            max_auto_amount_nok,
            error_cls=InvalidAutopostSettingsError,
            message=(
                "maksbeløp for automatisk bokføring må være større enn 0 og høyst 10 000 000 kr"
            ),
        )

    row = await db.scalar(
        select(AutopostSettings)
        .where(AutopostSettings.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = utc_now()
    if row is None:
        try:
            async with db.begin_nested():
                candidate = _default_settings(company.id)
                db.add(candidate)
                await db.flush()
            row = candidate
        except IntegrityError:
            row = await db.scalar(
                select(AutopostSettings)
                .where(AutopostSettings.company_id == company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            assert row is not None  # noqa: S101 - unique row just conflicted above

    if enabled is not None:
        row.enabled = enabled
    if min_confidence is not None:
        row.min_confidence = min_confidence
    if max_auto_amount_nok is not None:
        row.max_auto_amount_nok = max_auto_amount_nok
    if require_supplier_rule is not None:
        row.require_supplier_rule = require_supplier_rule
    if require_vat_registered_supplier is not None:
        row.require_vat_registered_supplier = require_vat_registered_supplier
    if book_as_supplier_invoice is not None:
        row.book_as_supplier_invoice = book_as_supplier_invoice
    row.updated_by_user_id = user_id
    row.updated_at = now
    await db.flush()
    return row


# --- Supplier & EHF line coding rules CRUD -------------------------------------------


async def _validate_account_for_purchase(
    db: AsyncSession, company: Company, account_number: str
) -> Account:
    cleaned = account_number.strip()
    if not cleaned:
        raise InvalidAutopostRuleError("kontonummer må fylles ut")
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise InvalidAutopostRuleError(f"konto {cleaned} finnes ikke i selskapets kontoplan")
    if not account.is_active:
        raise InvalidAutopostRuleError(f"konto {cleaned} er deaktivert i kontoplanen")
    if account.account_number in kontoplan.LOCKED_ACCOUNTS:
        raise InvalidAutopostRuleError(
            f"konto {cleaned} er reservert av {brand_name()} og kan ikke brukes i en "
            "konteringsregel"
        )
    if account.account_type not in (AccountType.KOSTNAD, AccountType.EIENDEL, AccountType.GJELD):
        raise InvalidAutopostRuleError(
            f"konto {cleaned} er en {account.account_type.value}skonto og kan ikke brukes på "
            "leverandørfakturaer"
        )
    return account


async def _validate_tax_code_for_purchase(
    db: AsyncSession, company: Company, tax_code: str
) -> TaxCode:
    cleaned = tax_code.strip()
    if not cleaned:
        raise InvalidAutopostRuleError("mva-kode må fylles ut")
    tax = await db.scalar(
        select(TaxCode).where(TaxCode.company_id == company.id, TaxCode.code == cleaned)
    )
    if tax is None:
        raise InvalidAutopostRuleError(f"mva-kode {cleaned} finnes ikke for dette selskapet")
    if kind_of(tax.standard_tax_code) is CodeKind.UTGAAENDE:
        raise InvalidAutopostRuleError(
            f"mva-kode {cleaned} er en utgående salgsmva-kode og kan ikke brukes på kjøp"
        )
    return tax


async def _validate_dimension_value(
    db: AsyncSession, company: Company, dimension_value_id: int | None
) -> int | None:
    if dimension_value_id is None:
        return None
    resolved = await dimensions.resolve(db, company=company, value_ids=[dimension_value_id])
    return resolved[0].id


async def list_rules(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[SupplierCodingRule]:
    """List supplier & EHF line coding rules for ``company`` ordered by priority."""
    stmt = select(SupplierCodingRule).where(SupplierCodingRule.company_id == company.id)
    if active_only:
        stmt = stmt.where(SupplierCodingRule.active.is_(True))
    stmt = stmt.order_by(SupplierCodingRule.priority.asc(), SupplierCodingRule.id.asc())
    return list(await db.scalars(stmt))


async def get_rule(db: AsyncSession, *, company: Company, rule_id: int) -> SupplierCodingRule:
    """Load one supplier coding rule scoped to ``company``, or raise 404."""
    rule = await db.scalar(
        select(SupplierCodingRule).where(
            SupplierCodingRule.id == rule_id,
            SupplierCodingRule.company_id == company.id,
        )
    )
    if rule is None:
        raise AutopostRuleNotFoundError("finner ikke leverandørregelen")
    return rule


async def create_rule(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    account_number: str,
    tax_code: str,
    priority: int = 100,
    supplier_orgnr: str | None = None,
    supplier_name_contains: str | None = None,
    line_keyword: str | None = None,
    dimension_value_id: int | None = None,
    max_amount_nok: Decimal | None = None,
    active: bool = True,
) -> SupplierCodingRule:
    """Create a validated deterministic supplier or EHF line-keyword coding rule."""
    if not 1 <= priority <= 10000:
        raise InvalidAutopostRuleError("prioritet må være mellom 1 og 10 000")
    cleaned_orgnr = _normalise_orgnr_optional(supplier_orgnr)
    cleaned_name = (supplier_name_contains or "").strip()[:160] or None
    cleaned_keyword = (line_keyword or "").strip()[:120] or None
    if cleaned_orgnr is None and cleaned_name is None and cleaned_keyword is None:
        raise InvalidAutopostRuleError(
            "oppgi minst organisasjonsnummer, leverandørnavn eller nøkkelord for fakturalinje"
        )
    if max_amount_nok is not None:
        max_amount_nok = _validate_max_amount(
            max_amount_nok,
            error_cls=InvalidAutopostRuleError,
            message="maksbeløp på regelen må være større enn 0 og høyst 10 000 000 kr",
        )

    account = await _validate_account_for_purchase(db, company, account_number)
    tax = await _validate_tax_code_for_purchase(db, company, tax_code)
    validated_dim_id = await _validate_dimension_value(db, company, dimension_value_id)

    rule = SupplierCodingRule(
        company_id=company.id,
        priority=priority,
        supplier_orgnr=cleaned_orgnr,
        supplier_name_contains=cleaned_name,
        line_keyword=cleaned_keyword,
        account_number=account.account_number,
        tax_code=tax.code,
        dimension_value_id=validated_dim_id,
        max_amount_nok=max_amount_nok,
        active=active,
        created_by_user_id=user_id,
        created_at=utc_now(),
    )
    db.add(rule)
    await db.flush()
    return rule


async def update_rule(
    db: AsyncSession,
    *,
    company: Company,
    rule_id: int,
    priority: int | None = None,
    supplier_orgnr: str | None = None,
    supplier_orgnr_set: bool = False,
    supplier_name_contains: str | None = None,
    supplier_name_set: bool = False,
    line_keyword: str | None = None,
    line_keyword_set: bool = False,
    account_number: str | None = None,
    tax_code: str | None = None,
    dimension_value_id: int | None = None,
    dimension_value_set: bool = False,
    max_amount_nok: Decimal | None = None,
    max_amount_set: bool = False,
    active: bool | None = None,
) -> SupplierCodingRule:
    """Update an existing company-scoped supplier coding rule."""
    rule = await get_rule(db, company=company, rule_id=rule_id)

    new_priority = rule.priority
    if priority is not None:
        if not 1 <= priority <= 10000:
            raise InvalidAutopostRuleError("prioritet må være mellom 1 og 10 000")
        new_priority = priority

    new_orgnr = (
        _normalise_orgnr_optional(supplier_orgnr) if supplier_orgnr_set else rule.supplier_orgnr
    )
    new_name = (
        (supplier_name_contains or "").strip()[:160] or None
        if supplier_name_set
        else rule.supplier_name_contains
    )
    new_keyword = (
        (line_keyword or "").strip()[:120] or None if line_keyword_set else rule.line_keyword
    )

    if new_orgnr is None and new_name is None and new_keyword is None:
        raise InvalidAutopostRuleError(
            "regelen må ha minst organisasjonsnummer, leverandørnavn eller nøkkelord"
        )

    new_account_number = rule.account_number
    if account_number is not None:
        account = await _validate_account_for_purchase(db, company, account_number)
        new_account_number = account.account_number
    new_tax_code = rule.tax_code
    if tax_code is not None:
        tax = await _validate_tax_code_for_purchase(db, company, tax_code)
        new_tax_code = tax.code
    new_dim_id = (
        await _validate_dimension_value(db, company, dimension_value_id)
        if dimension_value_set
        else rule.dimension_value_id
    )
    new_max_amount = rule.max_amount_nok
    if max_amount_set:
        if max_amount_nok is not None:
            new_max_amount = _validate_max_amount(
                max_amount_nok,
                error_cls=InvalidAutopostRuleError,
                message="maksbeløp på regelen må være større enn 0 og høyst 10 000 000 kr",
            )
        else:
            new_max_amount = None

    rule.priority = new_priority
    rule.supplier_orgnr = new_orgnr
    rule.supplier_name_contains = new_name
    rule.line_keyword = new_keyword
    rule.account_number = new_account_number
    rule.tax_code = new_tax_code
    rule.dimension_value_id = new_dim_id
    rule.max_amount_nok = new_max_amount
    if active is not None:
        rule.active = active

    await db.flush()
    return rule


async def delete_rule(db: AsyncSession, *, company: Company, rule_id: int) -> None:
    """Delete a supplier coding rule belonging to ``company``."""
    rule = await get_rule(db, company=company, rule_id=rule_id)
    await db.delete(rule)
    await db.flush()


# --- Pure deterministic matching engine ----------------------------------------------


def _rule_matches(
    rule: SupplierCodingRule,
    *,
    norm_orgnr: str | None,
    supplier_name_low: str,
    line_text_low: str,
) -> bool:
    if not rule.active:
        return False
    if rule.supplier_orgnr is not None and (
        norm_orgnr is None or norm_orgnr != rule.supplier_orgnr
    ):
        return False
    if (
        rule.supplier_name_contains is not None
        and rule.supplier_name_contains.casefold() not in supplier_name_low
    ):
        return False
    return not (rule.line_keyword is not None and rule.line_keyword.casefold() not in line_text_low)


def _rule_confidence(rule: SupplierCodingRule) -> Decimal:
    """Deterministic confidence score based on how tightly the rule anchors the invoice."""
    has_orgnr = rule.supplier_orgnr is not None
    has_name = rule.supplier_name_contains is not None
    has_kw = rule.line_keyword is not None
    if has_orgnr and has_kw:
        return Decimal("0.990")
    if has_orgnr:
        return Decimal("0.970")
    if has_name and has_kw:
        return Decimal("0.950")
    if has_name:
        return Decimal("0.930")
    # Keyword-only rule with no supplier anchor stays conservatively below default 0.920.
    return Decimal("0.880")


def _rule_sort_key(rule: SupplierCodingRule) -> tuple[int, int, int, int]:
    """Line-keyword rules take precedence over document-level fallbacks, then priority."""
    return (
        0 if rule.line_keyword is not None else 1,
        rule.priority,
        0 if rule.supplier_orgnr is not None else 1,
        rule.id or 0,
    )


def match_coding_rules(
    *,
    rules: Sequence[SupplierCodingRule],
    supplier_orgnr: str | None,
    supplier_name: str,
    lines: Sequence[IncomingLineForCoding],
) -> CodingMatchResult:
    """Match active supplier & EHF line-keyword rules across all invoice lines.

    Different lines on the same EHF invoice can match different rules via
    ``line_keyword`` (for example ``frakt`` -> 6100, ``lisens`` -> 6810, fallback
    supplier rule -> 6800).
    """
    norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
    supplier_name_low = supplier_name.casefold()
    ordered_rules = sorted((r for r in rules if r.active), key=_rule_sort_key)

    coded: list[CodedLineProposal] = []
    primary_rule_id: int | None = None
    for line in lines:
        line_text_low = line.description.casefold()
        matched: SupplierCodingRule | None = None
        for rule in ordered_rules:
            if _rule_matches(
                rule,
                norm_orgnr=norm_orgnr,
                supplier_name_low=supplier_name_low,
                line_text_low=line_text_low,
            ):
                matched = rule
                break
        if matched is not None:
            conf = _rule_confidence(matched)
            if primary_rule_id is None and matched.id is not None:
                primary_rule_id = matched.id
            coded.append(
                CodedLineProposal(
                    line_id=line.line_id,
                    description=line.description,
                    gross_amount=line.gross_amount,
                    net_amount=line.net_amount,
                    vat_amount=line.vat_amount,
                    account_number=matched.account_number,
                    tax_code=matched.tax_code,
                    dimension_value_id=matched.dimension_value_id,
                    matched_rule_id=matched.id,
                    rule_max_amount_nok=matched.max_amount_nok,
                    confidence=conf,
                    source=AutopostCodingSource.REGEL,
                    note=(
                        f"Matchet regel #{matched.id} (nøkkelord «{matched.line_keyword}»)"
                        if matched.line_keyword
                        else f"Matchet leverandørregel #{matched.id}"
                    ),
                )
            )
        else:
            coded.append(
                CodedLineProposal(
                    line_id=line.line_id,
                    description=line.description,
                    gross_amount=line.gross_amount,
                    net_amount=line.net_amount,
                    vat_amount=line.vat_amount,
                    account_number=None,
                    tax_code=None,
                    dimension_value_id=None,
                    matched_rule_id=None,
                    rule_max_amount_nok=None,
                    confidence=Decimal("0.000"),
                    source=None,
                    note="Ingen leverandørregel traff denne linjen",
                )
            )

    all_matched = bool(coded) and all(c.account_number is not None for c in coded)
    min_conf = min((c.confidence for c in coded), default=Decimal("0.000"))
    return CodingMatchResult(
        lines=tuple(coded),
        all_matched=all_matched,
        confidence=min_conf,
        coding_source=AutopostCodingSource.REGEL,
        primary_rule_id=primary_rule_id,
    )
