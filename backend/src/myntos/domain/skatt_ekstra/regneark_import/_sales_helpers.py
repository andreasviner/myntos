"""Helper dataclasses, grouping, FX/logo prefetch, and orphan-PDF cleanup for sales imports."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.models import DEFAULT_PAYMENT_TERM_DAYS, SUPPORTED_CURRENCIES
from myntos.domain.faktura.service._common import _MAX_EXCHANGE_RATE
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.skatt_ekstra.migrering import _clean_orgnr_input, _normalize_sales_tax_code
from myntos.domain.skatt_ekstra.regneark_import.common import (
    _name_key,
    _normalize_row,
    _parse_checked_decimal,
    _parse_country_code,
    _pick,
)
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _CITY_MAX,
    _POSTAL_CODE_MAX,
    _SAFT_LONG_TEXT_MAX,
)
from myntos.integrations import norgesbank
from myntos.saft.formats.common import parse_date
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SalesInvoiceImportOutcome:
    row_numbers: tuple[int, ...]
    invoice_ref: str
    customer_name: str
    customer_orgnr: str | None
    party_action: str  # "existing" | "will_create" | "created" | "inline" | "error"
    invoice_date: date | None
    due_date: date | None
    currency: str
    line_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    paid_date: date | None
    status: str  # "preview" | "draft_created" | "issued" | "issued_and_paid" | "error"
    message: str
    document_id: int | None = None
    document_number: str | None = None
    payment_voucher_id: int | None = None
    payment_voucher_no: str | None = None


@dataclass(frozen=True)
class SalesInvoiceSpreadsheetImportResult:
    dry_run: bool
    mode: Literal["utkast", "utstedt"]
    total_rows: int
    total_invoices: int
    valid_count: int
    created_count: int
    issued_count: int
    payments_recorded_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    invoices: tuple[SalesInvoiceImportOutcome, ...]


@dataclass
class _RawInvoiceGroup:
    ref_label: str
    has_explicit_ref: bool
    rows: list[tuple[int, dict[str, str]]]


def _group_invoice_rows(rows: list[dict[str, str]]) -> list[_RawInvoiceGroup]:
    """Group spreadsheet rows by explicit invoice reference, or one row per invoice when absent."""
    groups: list[_RawInvoiceGroup] = []
    by_ref: dict[str, _RawInvoiceGroup] = {}
    for idx, raw_row in enumerate(rows, start=1):
        row = _normalize_row(raw_row)
        ref = _pick(
            row,
            "fakturanr",
            "fakturanummer",
            "faktura_nr",
            "invoice_no",
            "invoice_number",
            "invoice",
            "nr",
            "bilagsnr",
            "bilagsnummer",
            "referanse",
            "ref",
        )
        if ref:
            key = ref.strip().lower()
            existing = by_ref.get(key)
            if existing is None:
                group = _RawInvoiceGroup(ref_label=ref.strip(), has_explicit_ref=True, rows=[])
                by_ref[key] = group
                groups.append(group)
            else:
                group = existing
            group.rows.append((idx, row))
        else:
            groups.append(
                _RawInvoiceGroup(
                    ref_label=f"Rad {idx}",
                    has_explicit_ref=False,
                    rows=[(idx, row)],
                )
            )
    return groups


def _sales_vat_code_for_company(
    raw_tax: str, *, company: Company, effective_date: date
) -> tuple[str | None, str | None]:
    """Resolve a sales VAT code respecting ``company`` VAT registration on ``effective_date``."""
    registered = vatstatus.registered_on(company, effective_date)
    if not registered:
        return "0", None
    code = _normalize_sales_tax_code(raw_tax, vat_registered=True)
    if code not in SALES_TAX_OPTIONS_BY_CODE:
        return None, f"ugyldig mva-kode eller sats: {raw_tax!r}"
    return code, None


def _sales_error_outcome(
    *,
    row_numbers: tuple[int, ...],
    invoice_ref: str,
    customer_name: str,
    customer_orgnr: str | None,
    invoice_date: date | None,
    due_date: date | None,
    currency: str,
    line_count: int,
    paid_date: date | None,
    message: str,
    net_total: Decimal = ZERO,
    vat_total: Decimal = ZERO,
    gross_total: Decimal = ZERO,
) -> SalesInvoiceImportOutcome:
    return SalesInvoiceImportOutcome(
        row_numbers=row_numbers,
        invoice_ref=invoice_ref,
        customer_name=customer_name,
        customer_orgnr=customer_orgnr,
        party_action="error",
        invoice_date=invoice_date,
        due_date=due_date,
        currency=currency,
        line_count=line_count,
        net_total=net_total,
        vat_total=vat_total,
        gross_total=gross_total,
        paid_date=paid_date,
        status="error",
        message=message,
    )


async def _prefetch_sales_fx_and_logo(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    groups: Sequence[_RawInvoiceGroup],
) -> tuple[logo_service.LogoImage | None, dict[tuple[str, date], norgesbank.Rate | None]]:
    """Release DB connection and preload optional logo and distinct FX rates before locking."""
    needed_fx: set[tuple[str, date]] = set()
    for grp in groups:
        g_ccy, g_rate, g_date = "", "", ""
        for _, r in grp.rows:
            g_ccy = g_ccy or _pick(r, "valuta", "currency", "currency_code")
            g_rate = g_rate or _pick(r, "valutakurs", "kurs", "exchange_rate")
            g_date = g_date or _pick(
                r, "fakturadato", "dato", "invoice_date", "date", "utstedelsesdato"
            )
        ccy = (g_ccy or "NOK").strip().upper()
        inv_dt = parse_date(g_date) if g_date else None
        if ccy != "NOK" and ccy in SUPPORTED_CURRENCIES and not g_rate and inv_dt is not None:
            needed_fx.add((ccy, inv_dt))

    if storage is None and not needed_fx:
        return None, {}

    await release_db_before_io(db)
    pre_logo = (
        await logo_service.load_logo(storage, company=company) if storage is not None else None
    )
    prefetched_fx_by_key: dict[tuple[str, date], norgesbank.Rate | None] = {}
    for ccy, inv_dt in sorted(needed_fx):
        try:
            prefetched_fx_by_key[(ccy, inv_dt)] = await norgesbank.rate_for(ccy, on=inv_dt)
        except norgesbank.RateUnavailableError:
            prefetched_fx_by_key[(ccy, inv_dt)] = None
    return pre_logo, prefetched_fx_by_key


@dataclass(frozen=True)
class _ValidatedInvoiceHeader:
    """Invoice-level metadata parsed and conflict-checked across all rows of one group."""

    customer_name: str
    cleaned_orgnr: str | None
    address: str
    postal_code: str
    city: str
    country: str | None
    raw_is_business: str
    raw_is_private: str
    invoice_date: date | None
    delivery_date: date | None
    raw_delivery_place: str
    due_date: date | None
    currency: str
    exchange_rate: Decimal | None
    paid_date: date | None
    raw_payment_method: str
    raw_note: str
    error: str | None


def _extract_and_validate_group_header(group: _RawInvoiceGroup) -> _ValidatedInvoiceHeader:
    """Collect invoice-level columns across ``group.rows``, rejecting conflicting values."""
    first_error: str | None = None
    customer_names: list[str] = []
    customer_name_keys: set[str] = set()
    orgnrs: list[str] = []
    currencies: list[str] = []
    invoice_dates: list[date] = []
    delivery_dates: list[date] = []
    due_dates: list[date] = []
    paid_dates: list[date] = []
    exchange_rates: list[Decimal] = []
    address = ""
    postal_code = ""
    city = ""
    raw_country = ""
    raw_is_business = ""
    raw_is_private = ""
    raw_delivery_place = ""
    raw_payment_method = ""
    raw_note = ""

    for _, row in group.rows:
        cname = _pick(
            row,
            "kunde",
            "kundenavn",
            "customer",
            "customer_name",
            "kjoper",
            "kjopernavn",
            "buyer",
            "buyer_name",
            "navn",
            "name",
        )
        if cname:
            ckey = _name_key(cname)
            if ckey not in customer_name_keys:
                customer_name_keys.add(ckey)
                customer_names.append(cname)

        row_orgnr = _pick(
            row,
            "orgnr",
            "org_nr",
            "organisasjonsnummer",
            "organisasjonsnr",
            "kunde_orgnr",
            "kunde_organisasjonsnummer",
            "customer_orgnr",
            "buyer_orgnr",
        )
        if row_orgnr:
            digits = _clean_orgnr_input(row_orgnr)
            if digits is None:
                if first_error is None:
                    first_error = f"ugyldig organisasjonsnummer: {row_orgnr!r}"
            else:
                try:
                    validated = validate_orgnr(digits)
                except InvalidOrgnrError as err:
                    if first_error is None:
                        first_error = str(err)
                else:
                    if validated not in orgnrs:
                        orgnrs.append(validated)

        if not address:
            address = _pick(
                row,
                "adresse",
                "gateadresse",
                "postadresse",
                "fakturaadresse",
                "kunde_adresse",
                "address",
                "address_line",
                "street_address",
            )
        if not postal_code:
            postal_code = _pick(row, "postnr", "postnummer", "postal_code", "zip", "zip_code")
        if not city:
            city = _pick(row, "poststed", "sted", "by", "city")
        if not raw_country:
            raw_country = _pick(row, "land", "landkode", "country")
        if not raw_is_business:
            raw_is_business = _pick(row, "bedrift", "er_bedrift", "buyer_is_business")
        if not raw_is_private:
            raw_is_private = _pick(row, "privat", "privatperson", "forbruker")
        if not raw_delivery_place:
            raw_delivery_place = _pick(row, "leveringssted", "delivery_place")
        if not raw_payment_method:
            raw_payment_method = _pick(
                row, "betalt_via", "betalingsmate", "betalingsmetode", "payment_method"
            )
        if not raw_note:
            raw_note = _pick(row, "notat", "merknad", "note")

        for raw_val, target_list, invalid_label in (
            (
                _pick(row, "fakturadato", "dato", "invoice_date", "date", "utstedelsesdato"),
                invoice_dates,
                "fakturadato",
            ),
            (_pick(row, "leveringsdato", "delivery_date"), delivery_dates, "leveringsdato"),
            (_pick(row, "forfallsdato", "forfall", "due_date"), due_dates, "forfallsdato"),
            (
                _pick(
                    row,
                    "betalt_dato",
                    "betalingsdato",
                    "innbetalt_dato",
                    "paid_date",
                    "paid_on",
                    "payment_date",
                ),
                paid_dates,
                "betalingsdato",
            ),
        ):
            if raw_val:
                parsed_dt = parse_date(raw_val)
                if parsed_dt is None:
                    if first_error is None:
                        first_error = f"ugyldig {invalid_label}: {raw_val!r}"
                elif parsed_dt not in target_list:
                    target_list.append(parsed_dt)

        row_ccy = _pick(row, "valuta", "currency", "currency_code")
        if row_ccy:
            norm_ccy = row_ccy.strip().upper()
            if norm_ccy not in currencies:
                currencies.append(norm_ccy)

        row_rate = _pick(row, "valutakurs", "kurs", "exchange_rate")
        if row_rate:
            parsed_rate = _parse_checked_decimal(
                row_rate, max_decimals=8, max_value=_MAX_EXCHANGE_RATE
            )
            if parsed_rate is None:
                if first_error is None:
                    first_error = f"ugyldig valutakurs: {row_rate!r}"
            elif parsed_rate not in exchange_rates:
                exchange_rates.append(parsed_rate)

    customer_name = customer_names[0] if customer_names else ""
    cleaned_orgnr = orgnrs[0] if orgnrs else None
    currency = currencies[0] if currencies else "NOK"
    invoice_date = invoice_dates[0] if invoice_dates else None
    delivery_date = delivery_dates[0] if delivery_dates else invoice_date
    due_date = (
        due_dates[0]
        if due_dates
        else (
            invoice_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)
            if invoice_date is not None
            else None
        )
    )
    paid_date = paid_dates[0] if paid_dates else None
    exchange_rate = exchange_rates[0] if (currency != "NOK" and exchange_rates) else None

    if len(customer_names) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike kundenavn på ulike rader "
            f"({customer_names[0]} / {customer_names[1]})"
        )
    elif not customer_name:
        first_error = "kundenavn mangler"
    elif first_error is None and len(orgnrs) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike organisasjonsnumre på ulike rader "
            f"({orgnrs[0]} / {orgnrs[1]})"
        )
    elif first_error is None and len(currencies) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike valutaer på ulike rader "
            f"({currencies[0]} / {currencies[1]})"
        )
    elif first_error is None and len(invoice_dates) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike fakturadatoer på ulike rader "
            f"({invoice_dates[0].isoformat()} / {invoice_dates[1].isoformat()})"
        )
    elif first_error is None and len(delivery_dates) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike leveringsdatoer på ulike rader "
            f"({delivery_dates[0].isoformat()} / {delivery_dates[1].isoformat()})"
        )
    elif first_error is None and len(due_dates) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike forfallsdatoer på ulike rader "
            f"({due_dates[0].isoformat()} / {due_dates[1].isoformat()})"
        )
    elif first_error is None and len(paid_dates) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike betalingsdatoer på ulike rader "
            f"({paid_dates[0].isoformat()} / {paid_dates[1].isoformat()})"
        )
    elif first_error is None and currency != "NOK" and len(exchange_rates) > 1:
        first_error = (
            f"fakturanummer {group.ref_label} har ulike valutakurser på ulike rader "
            f"({exchange_rates[0]} / {exchange_rates[1]})"
        )
    elif first_error is None and invoice_date is None:
        first_error = "fakturadato mangler"
    elif first_error is None and currency not in SUPPORTED_CURRENCIES:
        first_error = f"valutaen {currency!r} støttes ikke"

    country, country_err = _parse_country_code(raw_country)
    if first_error is None and country_err is not None:
        first_error = country_err
    if first_error is None and len(customer_name) > _SAFT_LONG_TEXT_MAX:
        first_error = f"kundenavnet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
    if first_error is None and len(address) > _SAFT_LONG_TEXT_MAX:
        first_error = f"adressen er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
    if first_error is None and len(city) > _CITY_MAX:
        first_error = f"poststedet er lengre enn {_CITY_MAX} tegn"
    if first_error is None and len(postal_code) > _POSTAL_CODE_MAX:
        first_error = f"postnummeret er lengre enn {_POSTAL_CODE_MAX} tegn"
    if first_error is None and len(raw_delivery_place) > _SAFT_LONG_TEXT_MAX:
        first_error = f"leveringsstedet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn"

    return _ValidatedInvoiceHeader(
        customer_name=customer_name,
        cleaned_orgnr=cleaned_orgnr,
        address=address,
        postal_code=postal_code,
        city=city,
        country=country,
        raw_is_business=raw_is_business,
        raw_is_private=raw_is_private,
        invoice_date=invoice_date,
        delivery_date=delivery_date,
        raw_delivery_place=raw_delivery_place,
        due_date=due_date,
        currency=currency,
        exchange_rate=exchange_rate,
        paid_date=paid_date,
        raw_payment_method=raw_payment_method,
        raw_note=raw_note,
        error=first_error,
    )


async def _commit_invoice_uninterruptible(
    db: AsyncSession,
    inflight_pdf_keys: list[str],
) -> None:
    """Commit one issued invoice, clearing ``inflight_pdf_keys`` only after commit lands.

    Shielding the commit with a ``committed`` flag guarantees that caller
    cancellation during ``db.commit()`` never deletes a just-committed PDF blob.
    """
    committed = False

    async def _commit() -> None:
        nonlocal committed
        await db.commit()
        committed = True

    try:
        await run_uninterruptible(_commit())
    finally:
        if committed:
            inflight_pdf_keys.clear()


async def _delete_blobs_uninterruptible(storage: DocumentStorage, keys: Sequence[str]) -> None:
    """Delete per-savepoint orphan blobs without rolling back the outer DB transaction."""
    if not keys:
        return

    async def _run() -> None:
        for key in keys:
            try:
                await storage.delete(key)
            except Exception:
                logger.warning("Could not delete orphaned sales import blob %s", key, exc_info=True)

    await run_uninterruptible(_run())
