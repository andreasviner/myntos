"""Recurring invoice templates (faste fakturaer / abonnement).

Templates hold customer, cadence, payment terms, language, optional document
discount, and validated Decimal-string invoice lines. Generating from a
template always creates a normal ``utkast`` :class:`SalesDocument` and advances
``next_issue_date``; it never auto-issues or transmits over Peppol without
explicit review.
"""

from __future__ import annotations

import calendar
import json
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.errors import (
    InvalidDiscountError,
    InvalidLanguageError,
    InvalidLineError,
    InvalidRecurringInvoiceError,
    NotACustomerError,
    RecurringInvoiceNotFoundError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_UNIT_CODE,
    SUPPORTED_LANGUAGES,
    RecurringInterval,
    RecurringInvoice,
    SalesDocument,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Account, AccountType, Company, PartyType
from myntos.domain.ledger.posting import ZERO

_MONTHS_PER_INTERVAL: Final[dict[RecurringInterval, int]] = {
    RecurringInterval.MAANEDLIG: 1,
    RecurringInterval.KVARTALSVIS: 3,
    RecurringInterval.HALVAARLIG: 6,
    RecurringInterval.AARLIG: 12,
}


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


def advance_date(current: date, interval: RecurringInterval) -> date:
    """Advance ``current`` by one ``interval``, clamping end-of-month dates safely."""
    months = _MONTHS_PER_INTERVAL[interval]
    total_months = (current.year * 12 + (current.month - 1)) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    day = min(current.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return stripped or None


def _check_language(language: str) -> str:
    cleaned = language.strip().lower()
    if cleaned not in SUPPORTED_LANGUAGES:
        raise InvalidLanguageError("støttede fakturaspråk er 'nb' (norsk) og 'en' (engelsk)")
    return cleaned


def _check_payment_terms(days: int) -> int:
    if not 0 <= days <= 365:
        raise InvalidRecurringInvoiceError("betalingsfrist må være mellom 0 og 365 dager")
    return days


def _check_discount(rate: Decimal, amount: Decimal) -> tuple[Decimal, Decimal]:
    if not ZERO <= rate <= Decimal(1):
        raise InvalidDiscountError("fakturarabatt i prosent må være mellom 0 og 100")
    if amount < ZERO:
        raise InvalidDiscountError("fakturarabatt i kroner kan ikke være negativ")
    if rate > ZERO and amount > ZERO:
        raise InvalidDiscountError(
            "velg enten prosentrabatt eller beløpsrabatt på fakturaen, ikke begge deler"
        )
    return rate, amount


async def _validate_and_serialize_lines(
    db: AsyncSession, company: Company, lines: Sequence[faktura_service.LineInput]
) -> str:
    if not lines:
        raise InvalidRecurringInvoiceError("en fast faktura må ha minst en linje")

    payload: list[dict[str, str | None]] = []
    for item in lines:
        desc = item.description.strip()
        if not desc:
            raise InvalidLineError("linjebeskrivelsen kan ikke være tom")
        if item.tax_code not in SALES_TAX_OPTIONS_BY_CODE:
            raise InvalidLineError(
                f"mva-koden {item.tax_code!r} kan ikke brukes på en salgsfaktura"
            )
        if company.is_private and TAX_CODES_BY_CODE[item.tax_code].rate > ZERO:
            raise InvalidLineError(
                "privatperson uten organisasjonsnummer kan ikke opprette fast faktura med "
                "merverdiavgift. Bruk mva-kode 0 (Ikke mva-registrert)"
            )
        if item.unit_code not in UNIT_CODES:
            raise InvalidLineError(f"ukjent enhet: {item.unit_code!r}")
        if item.quantity <= ZERO:
            raise InvalidLineError("antallet må være større enn null")
        if item.unit_price < ZERO:
            raise InvalidLineError("prisen kan ikke være negativ")
        if not ZERO <= item.discount_rate <= Decimal(1):
            raise InvalidLineError("rabatten må være mellom 0 og 100 prosent")

        income_account: str | None = None
        if item.income_account_number is not None and item.income_account_number.strip():
            acct_no = item.income_account_number.strip()
            account = await db.scalar(
                select(Account).where(
                    Account.company_id == company.id,
                    Account.account_number == acct_no,
                )
            )
            if account is None or account.account_type is not AccountType.INNTEKT:
                raise InvalidLineError(
                    f"salgskonto {acct_no} finnes ikke som inntektskonto i selskapets kontoplan"
                )
            income_account = acct_no

        payload.append(
            {
                "description": desc,
                "quantity": format(item.quantity, "f"),
                "unit_code": item.unit_code,
                "unit_price": format(item.unit_price, "f"),
                "tax_code": item.tax_code,
                "discount_rate": format(item.discount_rate, "f"),
                "income_account_number": income_account,
            }
        )
    return json.dumps(payload, ensure_ascii=False)


def parse_lines(lines_json: str) -> list[faktura_service.LineInput]:
    """Deserialise stored ``lines_json`` back into :class:`LineInput` entries."""
    try:
        raw = json.loads(lines_json)
    except json.JSONDecodeError as error:  # pragma: no cover - guarded on write
        raise InvalidRecurringInvoiceError("ugyldig linjedata på fast faktura") from error
    if not isinstance(raw, list) or not raw:
        raise InvalidRecurringInvoiceError("fast faktura mangler gyldige linjer")

    parsed: list[faktura_service.LineInput] = []
    for entry in raw:
        try:
            parsed.append(
                faktura_service.LineInput(
                    description=str(entry["description"]),
                    quantity=Decimal(str(entry["quantity"])),
                    unit_code=str(entry.get("unit_code") or DEFAULT_UNIT_CODE),
                    unit_price=Decimal(str(entry["unit_price"])),
                    tax_code=str(entry["tax_code"]),
                    discount_rate=Decimal(str(entry.get("discount_rate", "0"))),
                    income_account_number=entry.get("income_account_number"),
                )
            )
        except (KeyError, InvalidOperation, TypeError) as error:  # pragma: no cover
            raise InvalidRecurringInvoiceError("ugyldig linjeformat i fast faktura") from error
    return parsed


async def list_recurring(
    db: AsyncSession,
    *,
    company: Company,
    active_only: bool = False,
) -> list[RecurringInvoice]:
    """List recurring invoice templates belonging to ``company``."""
    query = (
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party))
        .where(RecurringInvoice.company_id == company.id)
    )
    if active_only:
        query = query.where(RecurringInvoice.active.is_(True))
    result = await db.scalars(
        query.order_by(
            RecurringInvoice.active.desc(),
            RecurringInvoice.next_issue_date,
            RecurringInvoice.id,
        )
    )
    return list(result)


async def get_recurring(
    db: AsyncSession, *, company: Company, recurring_id: int
) -> RecurringInvoice:
    """Fetch one recurring invoice template strictly scoped to ``company``."""
    template = await db.scalar(
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party))
        .where(RecurringInvoice.id == recurring_id, RecurringInvoice.company_id == company.id)
    )
    if template is None:
        raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
    return template


async def create_recurring(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
    title: str,
    interval: RecurringInterval,
    next_issue_date: date,
    lines: Sequence[faktura_service.LineInput],
    end_date: date | None = None,
    payment_terms_days: int = DEFAULT_PAYMENT_TERM_DAYS,
    language: str | None = None,
    delivery_place: str | None = None,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    note: str | None = None,
    document_discount_rate: Decimal = ZERO,
    document_discount_amount: Decimal = ZERO,
    active: bool = True,
    created_by_user_id: int | None = None,
) -> RecurringInvoice:
    """Create a recurring invoice template for a customer in ``company``."""
    party = await party_service.get_party(db, company=company, party_pk=party_id)
    if party.party_type is not PartyType.KUNDE:
        raise NotACustomerError("en fast faktura kan bare knyttes til en kunde")

    cleaned_title = title.strip()
    if not cleaned_title:
        raise InvalidRecurringInvoiceError("tittel kan ikke være tom")
    if end_date is not None and end_date < next_issue_date:
        raise InvalidRecurringInvoiceError("sluttdato kan ikke være før neste fakturadato")

    terms = _check_payment_terms(payment_terms_days)
    resolved_lang = _check_language(
        language if language is not None else (party.invoice_language or DEFAULT_LANGUAGE)
    )
    checked_rate, checked_amount = _check_discount(document_discount_rate, document_discount_amount)
    lines_json = await _validate_and_serialize_lines(db, company, lines)

    now = utc_now()
    template = RecurringInvoice(
        company_id=company.id,
        party_id=party.id,
        title=cleaned_title,
        interval=interval,
        next_issue_date=next_issue_date,
        end_date=end_date,
        payment_terms_days=terms,
        language=resolved_lang,
        delivery_place=_clean_text(delivery_place),
        buyer_reference=_clean_text(buyer_reference),
        order_reference=_clean_text(order_reference),
        note=_clean_text(note),
        document_discount_rate=checked_rate,
        document_discount_amount=checked_amount,
        lines_json=lines_json,
        active=active,
        created_by_user_id=created_by_user_id,
        created_at=now,
        updated_at=now,
    )
    template.party = party
    db.add(template)
    await db.flush()
    return template


async def update_recurring(
    db: AsyncSession,
    *,
    company: Company,
    recurring_id: int,
    party_id: int | _UnsetType = UNSET,
    title: str | _UnsetType = UNSET,
    interval: RecurringInterval | _UnsetType = UNSET,
    next_issue_date: date | _UnsetType = UNSET,
    end_date: date | None | _UnsetType = UNSET,
    payment_terms_days: int | _UnsetType = UNSET,
    language: str | _UnsetType = UNSET,
    delivery_place: str | None | _UnsetType = UNSET,
    buyer_reference: str | None | _UnsetType = UNSET,
    order_reference: str | None | _UnsetType = UNSET,
    note: str | None | _UnsetType = UNSET,
    document_discount_rate: Decimal | _UnsetType = UNSET,
    document_discount_amount: Decimal | _UnsetType = UNSET,
    lines: Sequence[faktura_service.LineInput] | _UnsetType = UNSET,
    active: bool | _UnsetType = UNSET,
) -> RecurringInvoice:
    """Update fields on an existing recurring invoice template."""
    template = await get_recurring(db, company=company, recurring_id=recurring_id)

    if not isinstance(party_id, _UnsetType):
        party = await party_service.get_party(db, company=company, party_pk=party_id)
        if party.party_type is not PartyType.KUNDE:
            raise NotACustomerError("en fast faktura kan bare knyttes til en kunde")
        template.party_id = party.id
        template.party = party
    if not isinstance(title, _UnsetType):
        cleaned = title.strip()
        if not cleaned:
            raise InvalidRecurringInvoiceError("tittel kan ikke være tom")
        template.title = cleaned
    if not isinstance(interval, _UnsetType):
        template.interval = interval
    if not isinstance(next_issue_date, _UnsetType):
        template.next_issue_date = next_issue_date
    if not isinstance(end_date, _UnsetType):
        template.end_date = end_date
    if not isinstance(payment_terms_days, _UnsetType):
        template.payment_terms_days = _check_payment_terms(payment_terms_days)
    if not isinstance(language, _UnsetType):
        template.language = _check_language(language)
    if not isinstance(delivery_place, _UnsetType):
        template.delivery_place = _clean_text(delivery_place)
    if not isinstance(buyer_reference, _UnsetType):
        template.buyer_reference = _clean_text(buyer_reference)
    if not isinstance(order_reference, _UnsetType):
        template.order_reference = _clean_text(order_reference)
    if not isinstance(note, _UnsetType):
        template.note = _clean_text(note)
    if not isinstance(active, _UnsetType):
        template.active = active

    if (
        template.active
        and template.end_date is not None
        and template.end_date < template.next_issue_date
    ):
        raise InvalidRecurringInvoiceError("sluttdato kan ikke være før neste fakturadato")

    next_rate = (
        template.document_discount_rate
        if isinstance(document_discount_rate, _UnsetType)
        else document_discount_rate
    )
    next_amount = (
        template.document_discount_amount
        if isinstance(document_discount_amount, _UnsetType)
        else document_discount_amount
    )
    template.document_discount_rate, template.document_discount_amount = _check_discount(
        next_rate, next_amount
    )

    if not isinstance(lines, _UnsetType):
        template.lines_json = await _validate_and_serialize_lines(db, company, lines)

    template.updated_at = utc_now()
    await db.flush()
    return template


async def delete_recurring(db: AsyncSession, *, company: Company, recurring_id: int) -> None:
    """Delete a recurring invoice template without affecting previously generated drafts."""
    template = await get_recurring(db, company=company, recurring_id=recurring_id)
    await db.delete(template)
    await db.flush()


async def generate_draft(
    db: AsyncSession,
    *,
    company: Company,
    recurring_id: int,
    now: datetime | None = None,
) -> tuple[SalesDocument, RecurringInvoice]:
    """Create a normal draft invoice from ``recurring_id`` and advance its schedule.

    Never issues or sends over Peppol: the generated document is always an
    editable ``utkast`` for human review before issue.
    """
    template = await db.scalar(
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party))
        .where(RecurringInvoice.id == recurring_id, RecurringInvoice.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if template is None:
        raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
    if not template.active:
        raise InvalidRecurringInvoiceError("den faste fakturaen er deaktivert")
    if template.end_date is not None and template.next_issue_date > template.end_date:
        raise InvalidRecurringInvoiceError("sluttdatoen for den faste fakturaen er passert")

    issue_for = template.next_issue_date
    parsed_lines = parse_lines(template.lines_json)
    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=template.party_id,
        delivery_date=issue_for,
        delivery_place=template.delivery_place or company.city,
        due_date=issue_for + timedelta(days=template.payment_terms_days),
        buyer_reference=template.buyer_reference,
        order_reference=template.order_reference,
        note=template.note,
        document_discount_rate=template.document_discount_rate,
        document_discount_amount=template.document_discount_amount,
        language=template.language,
        lines=parsed_lines,
        today=issue_for,
    )

    stamp = now or utc_now()
    next_date = advance_date(issue_for, template.interval)
    template.next_issue_date = next_date
    template.last_generated_at = stamp
    template.updated_at = stamp
    if template.end_date is not None and next_date > template.end_date:
        template.active = False
    await db.flush()
    return draft, template


async def generate_due_drafts(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
    now: datetime | None = None,
) -> list[tuple[SalesDocument, RecurringInvoice]]:
    """Create one draft per active template in ``company`` due on or before ``today``."""
    as_of = today or faktura_payments.today_in_norway()
    due_ids = list(
        await db.scalars(
            select(RecurringInvoice.id)
            .where(
                RecurringInvoice.company_id == company.id,
                RecurringInvoice.active.is_(True),
                RecurringInvoice.next_issue_date <= as_of,
            )
            .order_by(RecurringInvoice.next_issue_date, RecurringInvoice.id)
        )
    )
    results: list[tuple[SalesDocument, RecurringInvoice]] = []
    for template_id in due_ids:
        template = await db.scalar(
            select(RecurringInvoice)
            .where(RecurringInvoice.id == template_id, RecurringInvoice.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if template is None or not template.active or template.next_issue_date > as_of:
            continue
        if template.end_date is not None and template.next_issue_date > template.end_date:
            template.active = False
            await db.flush()
            continue
        results.append(await generate_draft(db, company=company, recurring_id=template_id, now=now))
    return results
