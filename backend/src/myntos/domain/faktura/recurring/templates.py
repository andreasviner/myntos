"""Recurring invoice template CRUD, validation, and run history queries."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.doc_mail import _validate_email_address
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.errors import (
    InvalidDiscountError,
    InvalidLanguageError,
    InvalidLineError,
    InvalidPdfStyleError,
    InvalidRecurringInvoiceError,
    NotACustomerError,
    RecurringInvoiceNotFoundError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_UNIT_CODE,
    SUPPORTED_CURRENCIES,
    SUPPORTED_LANGUAGES,
    SUPPORTED_PDF_STYLES,
    PdfStyle,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringInvoiceRun,
)
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.recurring.placeholders import advance_date
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT, TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidRecurringSetupError
from myntos.domain.ledger.models import Account, AccountType, Company, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.test_company import require_non_test_company


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()

RecurringSetupMissingCode = Literal["bank_account", "email", "confirmation"]

_MISSING_SETUP_LABELS_NB: dict[RecurringSetupMissingCode, str] = {
    "bank_account": "bankkonto for selskapet",
    "email": "svaradresse (Svar til)",
    "confirmation": "bekreftelse av standard leveringsmåte og eventuell blindkopi",
}


def recurring_setup_missing_requirements(company: Company) -> list[RecurringSetupMissingCode]:
    """Return missing company prerequisites for recurring invoices in canonical order."""
    missing: list[RecurringSetupMissingCode] = []
    if len(company.bank_accounts) == 0:
        missing.append("bank_account")
    if not (company.email or "").strip():
        missing.append("email")
    if company.recurring_setup_completed_at is None:
        missing.append("confirmation")
    return missing


def require_recurring_setup_complete(company: Company) -> None:
    """Refuse creating a recurring invoice template until company recurring setup is complete."""
    missing = recurring_setup_missing_requirements(company)
    if not missing:
        return
    labels = ", ".join(_MISSING_SETUP_LABELS_NB[code] for code in missing)
    raise InvalidRecurringSetupError(
        f"fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. Mangler: {labels}"
    )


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


def _check_pdf_style(pdf_style: str | PdfStyle | None) -> str | None:
    if pdf_style is None:
        return None
    raw = pdf_style.value if isinstance(pdf_style, PdfStyle) else str(pdf_style)
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned not in SUPPORTED_PDF_STYLES:
        raise InvalidPdfStyleError(
            "ukjent fakturautseende; velg standard, moderne, klassisk, minimalistisk eller kontrast"
        )
    return cleaned


def _check_currency(currency_code: str) -> str:
    cleaned = currency_code.strip().upper()
    if cleaned not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrencyError(f"valutaen {cleaned!r} støttes ikke på salgsfaktura")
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


def _check_automation_mode(mode: str | RecurringAutomationMode) -> str:
    raw = mode.value if isinstance(mode, RecurringAutomationMode) else str(mode).strip().lower()
    try:
        return RecurringAutomationMode(raw).value
    except ValueError as error:
        raise InvalidRecurringInvoiceError(
            "ugyldig automatiseringsmodus; velg manuell, auto_utkast eller auto_send"
        ) from error


def _check_delivery_channel(channel: str | RecurringDeliveryChannel) -> str:
    raw = (
        channel.value
        if isinstance(channel, RecurringDeliveryChannel)
        else str(channel).strip().lower()
    )
    try:
        return RecurringDeliveryChannel(raw).value
    except ValueError as error:
        raise InvalidRecurringInvoiceError(
            "ugyldig leveringskanal; velg auto, ehf, epost, ehf_og_epost eller ingen"
        ) from error


def _check_recipient_email(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if cleaned is None:
        return None
    try:
        return _validate_email_address(cleaned, field_label="mottakerens e-postadresse")
    except InvalidPortalRequestError as error:
        raise InvalidRecurringInvoiceError(str(error)) from error


def _check_bcc_email(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if cleaned is None:
        return None
    try:
        return _validate_email_address(cleaned, field_label="blindkopi-adressen")
    except InvalidPortalRequestError as error:
        raise InvalidRecurringInvoiceError(str(error)) from error


def _check_delivery_requirements(
    *,
    automation_mode: str,
    delivery_channel: str,
    recipient_email: str | None,
) -> None:
    if (
        automation_mode == RecurringAutomationMode.AUTO_SEND.value
        and delivery_channel
        in {RecurringDeliveryChannel.EPOST.value, RecurringDeliveryChannel.EHF_OG_EPOST.value}
        and not recipient_email
    ):
        raise InvalidRecurringInvoiceError(
            "oppgi mottakerens e-postadresse når den faste fakturaen skal sendes på e-post"
        )


async def validate_and_serialize_lines(
    db: AsyncSession, company: Company, lines: Sequence[faktura_service.LineInput]
) -> str:
    """Validate recurring template lines and encode as deterministic Decimal JSON."""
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
            if account is None and acct_no == EXEMPT_SALES_ACCOUNT:
                account = await kontoplan.ensure_seeded_account(
                    db, company=company, number=EXEMPT_SALES_ACCOUNT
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
        except (
            KeyError,
            InvalidOperation,
            TypeError,
        ) as error:  # pragma: no cover - guarded on write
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
        .options(selectinload(RecurringInvoice.party), selectinload(RecurringInvoice.project))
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
    db: AsyncSession, *, company: Company, recurring_id: int, for_update: bool = False
) -> RecurringInvoice:
    """Fetch one recurring invoice template strictly scoped to ``company``."""
    stmt = (
        select(RecurringInvoice)
        .options(selectinload(RecurringInvoice.party), selectinload(RecurringInvoice.project))
        .where(RecurringInvoice.id == recurring_id, RecurringInvoice.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    template = await db.scalar(stmt)
    if template is None:
        raise RecurringInvoiceNotFoundError("finner ikke den faste fakturaen")
    return template


async def list_runs(
    db: AsyncSession,
    *,
    company: Company,
    recurring_id: int,
    limit: int = 50,
) -> list[RecurringInvoiceRun]:
    """List execution history rows for one recurring invoice template in ``company``."""
    await get_recurring(db, company=company, recurring_id=recurring_id)
    rows = await db.scalars(
        select(RecurringInvoiceRun)
        .options(selectinload(RecurringInvoiceRun.sales_document))
        .where(
            RecurringInvoiceRun.company_id == company.id,
            RecurringInvoiceRun.recurring_invoice_id == recurring_id,
        )
        .order_by(RecurringInvoiceRun.executed_at.desc(), RecurringInvoiceRun.id.desc())
        .limit(max(1, min(limit, 200)))
    )
    return list(rows)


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
    pdf_style: str | PdfStyle | None = None,
    currency_code: str = "NOK",
    bank_account_id: int | None = None,
    payment_reference_auto: bool | None = None,
    buyer_is_business: bool | None = None,
    reverse_charge: bool = False,
    delivery_place: str | None = None,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    project_reference: str | None = None,
    project_id: int | None = None,
    dimension_value_ids: Sequence[int] = (),
    note: str | None = None,
    document_discount_rate: Decimal = ZERO,
    document_discount_amount: Decimal = ZERO,
    automation_mode: str | RecurringAutomationMode = RecurringAutomationMode.MANUELL,
    delivery_channel: str | RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO,
    recipient_email: str | None = None,
    bcc_email: str | None = None,
    email_subject: str | None = None,
    email_message: str | None = None,
    include_share_link: bool = True,
    active: bool = True,
    created_by_user_id: int | None = None,
) -> RecurringInvoice:
    """Create a recurring invoice template for a customer in ``company``."""
    require_recurring_setup_complete(company)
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
    resolved_style = _check_pdf_style(pdf_style)
    resolved_currency = _check_currency(currency_code)
    resolved_bank_id: int | None = None
    if bank_account_id is not None:
        chosen_bank = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_id
        )
        if not chosen_bank.is_invoice_eligible:
            raise InvalidBankAccountError(
                "en aksjemegler- eller annen innskuddskonto kan ikke brukes som "
                "mottakerkonto på faktura"
            )
        resolved_bank_id = chosen_bank.id

    checked_rate, checked_amount = _check_discount(document_discount_rate, document_discount_amount)
    resolved_mode = _check_automation_mode(automation_mode)
    resolved_channel = _check_delivery_channel(delivery_channel)
    if getattr(company, "is_test", False):
        if resolved_mode == RecurringAutomationMode.AUTO_SEND.value:
            require_non_test_company(company, feature="Automatisk utsending av faste fakturaer")
        if resolved_channel != RecurringDeliveryChannel.INGEN.value:
            resolved_channel = RecurringDeliveryChannel.INGEN.value
    raw_email = (
        recipient_email
        if recipient_email is not None
        else (
            party.email
            if resolved_channel
            in {
                RecurringDeliveryChannel.AUTO.value,
                RecurringDeliveryChannel.EPOST.value,
                RecurringDeliveryChannel.EHF_OG_EPOST.value,
            }
            else None
        )
    )
    checked_email = _check_recipient_email(raw_email)
    checked_bcc = _check_bcc_email(bcc_email)
    _check_delivery_requirements(
        automation_mode=resolved_mode,
        delivery_channel=resolved_channel,
        recipient_email=checked_email,
    )
    lines_json = await validate_and_serialize_lines(db, company, lines)
    resolved_buyer_is_business = (
        bool(party.orgnr) if buyer_is_business is None else bool(buyer_is_business)
    )

    from myntos.domain.timer import project_dimension

    resolved_project, merged_dim_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=company,
        project_id=project_id,
        dimension_value_ids=dimension_value_ids,
    )
    if merged_dim_ids:
        await dimension_service.resolve(db, company=company, value_ids=merged_dim_ids)
    cleaned_project_ref = _clean_text(project_reference)
    if cleaned_project_ref is None and resolved_project is not None:
        cleaned_project_ref = resolved_project.code[:128]

    now = utc_now()
    template = RecurringInvoice(
        company_id=company.id,
        party_id=party.id,
        title=cleaned_title,
        interval=interval,
        next_issue_date=next_issue_date,
        anchor_day=next_issue_date.day,
        end_date=end_date,
        payment_terms_days=terms,
        language=resolved_lang,
        pdf_style=resolved_style,
        currency_code=resolved_currency,
        bank_account_id=resolved_bank_id,
        payment_reference_auto=payment_reference_auto,
        buyer_is_business=resolved_buyer_is_business,
        reverse_charge=reverse_charge,
        delivery_place=_clean_text(delivery_place),
        buyer_reference=_clean_text(buyer_reference),
        order_reference=_clean_text(order_reference),
        project_reference=cleaned_project_ref,
        project_id=resolved_project.id if resolved_project is not None else None,
        note=_clean_text(note),
        document_discount_rate=checked_rate,
        document_discount_amount=checked_amount,
        lines_json=lines_json,
        automation_mode=resolved_mode,
        delivery_channel=resolved_channel,
        recipient_email=checked_email,
        bcc_email=checked_bcc,
        email_subject=_clean_text(email_subject),
        email_message=_clean_text(email_message),
        include_share_link=include_share_link,
        active=active,
        failure_count=0,
        created_by_user_id=created_by_user_id,
        created_at=now,
        updated_at=now,
    )
    template.party = party
    template.project = resolved_project
    template.set_dimension_value_ids(merged_dim_ids)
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
    end_date: date | _UnsetType | None = UNSET,
    payment_terms_days: int | _UnsetType = UNSET,
    language: str | _UnsetType = UNSET,
    pdf_style: str | PdfStyle | _UnsetType | None = UNSET,
    currency_code: str | _UnsetType = UNSET,
    bank_account_id: int | _UnsetType | None = UNSET,
    payment_reference_auto: bool | _UnsetType | None = UNSET,
    buyer_is_business: bool | _UnsetType = UNSET,
    reverse_charge: bool | _UnsetType = UNSET,
    delivery_place: str | _UnsetType | None = UNSET,
    buyer_reference: str | _UnsetType | None = UNSET,
    order_reference: str | _UnsetType | None = UNSET,
    project_reference: str | _UnsetType | None = UNSET,
    project_id: int | _UnsetType | None = UNSET,
    dimension_value_ids: Sequence[int] | _UnsetType = UNSET,
    note: str | _UnsetType | None = UNSET,
    document_discount_rate: Decimal | _UnsetType = UNSET,
    document_discount_amount: Decimal | _UnsetType = UNSET,
    lines: Sequence[faktura_service.LineInput] | _UnsetType = UNSET,
    automation_mode: str | RecurringAutomationMode | _UnsetType = UNSET,
    delivery_channel: str | RecurringDeliveryChannel | _UnsetType = UNSET,
    recipient_email: str | _UnsetType | None = UNSET,
    bcc_email: str | _UnsetType | None = UNSET,
    email_subject: str | _UnsetType | None = UNSET,
    email_message: str | _UnsetType | None = UNSET,
    include_share_link: bool | _UnsetType = UNSET,
    active: bool | _UnsetType = UNSET,
    catch_up_missed: bool = False,
    today: date | None = None,
) -> RecurringInvoice:
    """Update fields on an existing recurring invoice template.

    When resuming a paused template (``active`` transitioning ``False -> True``)
    without supplying a new ``next_issue_date`` and with ``catch_up_missed=False``
    (default), ``next_issue_date`` advances forward to today or the next upcoming
    period so paused months are never blasted out as back-dated overdue invoices.
    """
    template = await get_recurring(db, company=company, recurring_id=recurring_id, for_update=True)
    was_paused = not template.active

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
        if next_issue_date != template.next_issue_date:
            template.next_issue_date = next_issue_date
            template.anchor_day = next_issue_date.day
        elif template.anchor_day is None:
            template.anchor_day = next_issue_date.day
    if not isinstance(end_date, _UnsetType):
        template.end_date = end_date
    if not isinstance(payment_terms_days, _UnsetType):
        template.payment_terms_days = _check_payment_terms(payment_terms_days)
    if not isinstance(language, _UnsetType):
        template.language = _check_language(language)
    if not isinstance(pdf_style, _UnsetType):
        template.pdf_style = _check_pdf_style(pdf_style)
    if not isinstance(currency_code, _UnsetType):
        template.currency_code = _check_currency(currency_code)
    if not isinstance(bank_account_id, _UnsetType):
        if bank_account_id is None:
            template.bank_account_id = None
        else:
            chosen_bank = await ledger_service.get_bank_account(
                db, company=company, bank_account_pk=bank_account_id
            )
            if not chosen_bank.is_invoice_eligible:
                raise InvalidBankAccountError(
                    "en aksjemegler- eller annen innskuddskonto kan ikke brukes som "
                    "mottakerkonto på faktura"
                )
            template.bank_account_id = chosen_bank.id
    if not isinstance(payment_reference_auto, _UnsetType):
        template.payment_reference_auto = payment_reference_auto
    if not isinstance(buyer_is_business, _UnsetType):
        template.buyer_is_business = buyer_is_business
    if not isinstance(reverse_charge, _UnsetType):
        template.reverse_charge = reverse_charge
    if not isinstance(delivery_place, _UnsetType):
        template.delivery_place = _clean_text(delivery_place)
    if not isinstance(buyer_reference, _UnsetType):
        template.buyer_reference = _clean_text(buyer_reference)
    if not isinstance(order_reference, _UnsetType):
        template.order_reference = _clean_text(order_reference)
    if not isinstance(project_reference, _UnsetType):
        template.project_reference = _clean_text(project_reference)
    if not isinstance(project_id, _UnsetType) or not isinstance(dimension_value_ids, _UnsetType):
        from myntos.domain.timer import project_dimension

        old_proj_dim = template.project.dimension_value_id if template.project is not None else None
        base_dims = (
            list(dimension_value_ids)
            if not isinstance(dimension_value_ids, _UnsetType)
            else template.get_dimension_value_ids()
        )
        if not isinstance(project_id, _UnsetType):
            if old_proj_dim is not None and isinstance(dimension_value_ids, _UnsetType):
                base_dims = [d for d in base_dims if d != old_proj_dim]
            if project_id is None:
                template.project_id = None
                template.project = None
                if base_dims:
                    await dimension_service.resolve(db, company=company, value_ids=base_dims)
                template.set_dimension_value_ids(base_dims)
            else:
                resolved_proj, merged_dims = await project_dimension.resolve_project_dimension_ids(
                    db,
                    company=company,
                    project_id=project_id,
                    dimension_value_ids=base_dims,
                )
                if merged_dims:
                    await dimension_service.resolve(db, company=company, value_ids=merged_dims)
                template.project_id = resolved_proj.id if resolved_proj is not None else None
                template.project = resolved_proj
                template.set_dimension_value_ids(merged_dims)
                if (
                    isinstance(project_reference, _UnsetType)
                    and template.project_reference is None
                    and resolved_proj is not None
                ):
                    template.project_reference = resolved_proj.code[:128]
        else:
            effective_dims = list(base_dims)
            if template.project_id is not None:
                _, effective_dims = await project_dimension.resolve_project_dimension_ids(
                    db,
                    company=company,
                    project_id=template.project_id,
                    dimension_value_ids=effective_dims,
                    require_active=False,
                )
            if effective_dims:
                await dimension_service.resolve(db, company=company, value_ids=effective_dims)
            template.set_dimension_value_ids(effective_dims)
    if not isinstance(note, _UnsetType):
        template.note = _clean_text(note)
    if not isinstance(automation_mode, _UnsetType):
        next_mode = _check_automation_mode(automation_mode)
        if (
            getattr(company, "is_test", False)
            and next_mode == RecurringAutomationMode.AUTO_SEND.value
        ):
            require_non_test_company(company, feature="Automatisk utsending av faste fakturaer")
        template.automation_mode = next_mode
    if not isinstance(delivery_channel, _UnsetType):
        next_channel = _check_delivery_channel(delivery_channel)
        if (
            getattr(company, "is_test", False)
            and next_channel != RecurringDeliveryChannel.INGEN.value
        ):
            next_channel = RecurringDeliveryChannel.INGEN.value
        template.delivery_channel = next_channel
    if not isinstance(recipient_email, _UnsetType):
        template.recipient_email = _check_recipient_email(recipient_email)
    if not isinstance(bcc_email, _UnsetType):
        template.bcc_email = _check_bcc_email(bcc_email)
    if not isinstance(email_subject, _UnsetType):
        template.email_subject = _clean_text(email_subject)
    if not isinstance(email_message, _UnsetType):
        template.email_message = _clean_text(email_message)
    if not isinstance(include_share_link, _UnsetType):
        template.include_share_link = include_share_link
    if not isinstance(active, _UnsetType):
        template.active = active

    if (
        was_paused
        and template.active
        and isinstance(next_issue_date, _UnsetType)
        and not catch_up_missed
    ):
        as_of = today or faktura_payments.today_in_norway()
        effective_anchor = template.anchor_day or template.next_issue_date.day
        if template.anchor_day is None:
            template.anchor_day = effective_anchor
        while template.next_issue_date < as_of:
            stepped = advance_date(
                template.next_issue_date, template.interval, anchor_day=effective_anchor
            )
            if stepped <= template.next_issue_date:
                break
            template.next_issue_date = stepped

    if (
        template.active
        and template.end_date is not None
        and template.end_date < template.next_issue_date
    ):
        raise InvalidRecurringInvoiceError("sluttdato kan ikke være før neste fakturadato")

    _check_delivery_requirements(
        automation_mode=template.automation_mode,
        delivery_channel=template.delivery_channel,
        recipient_email=template.recipient_email,
    )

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
        template.lines_json = await validate_and_serialize_lines(db, company, lines)

    # Editing or reactivating a template clears its daily failure backoff so the
    # user's fix can execute cleanly on the next sweep or manual run.
    template.last_attempt_on = None
    template.last_run_error = None
    template.failure_count = 0
    template.updated_at = utc_now()
    await db.flush()
    return template


async def delete_recurring(db: AsyncSession, *, company: Company, recurring_id: int) -> None:
    """Delete a recurring invoice template without affecting previously generated drafts."""
    template = await get_recurring(db, company=company, recurring_id=recurring_id)
    await db.delete(template)
    await db.flush()
