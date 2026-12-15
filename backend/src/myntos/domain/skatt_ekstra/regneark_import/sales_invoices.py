"""Sales invoices CSV and Excel (``.xlsx``) importer (drafts, issued invoices, and payments)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura import compliance
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.errors import FakturaError, InvoiceNotCompliantError
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    SUPPORTED_CURRENCIES,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.totals import line_net, totals
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.errors import InvalidOrgnrError, LedgerError
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.skatt_ekstra._common import parse_tabular_rows
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering import _clean_orgnr_input, _normalize_sales_tax_code
from myntos.domain.skatt_ekstra.regneark_import.common import (
    _check_date_postable_readonly,
    _derive_unit_price_from_gross,
    _name_key,
    _normalize_row,
    _parse_checked_decimal,
    _parse_country_code,
    _parse_discount_rate,
    _parse_payment_method,
    _parse_unit_code,
    _pick,
    _validate_raw_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _PRICE_QUANT,
    _SAFT_LONG_TEXT_MAX,
    _SAFT_POSTAL_CODE_MAX,
    _SALES_INVOICE_HEADERS,
    MAX_SPREADSHEET_ROWS,
)
from myntos.saft.formats.common import parse_date
from myntos.storage.base import DocumentStorage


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


async def import_sales_invoices_spreadsheet(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    raw_bytes: bytes,
    mode: Literal["utkast", "utstedt"] = "utkast",
    create_missing_parties: bool = True,
    register_payments: bool = False,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> SalesInvoiceSpreadsheetImportResult:
    """Import sales invoices from CSV or Excel (``.xlsx``) as drafts or issued invoices."""
    if mode not in ("utkast", "utstedt"):
        raise InvalidMigrationDataError("mode må være 'utkast' eller 'utstedt'")
    if mode == "utstedt" and not dry_run and storage is None:
        raise InvalidMigrationDataError("dokumentlagring mangler for utstedelse av fakturaer")
    _validate_raw_spreadsheet(raw_bytes)

    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("faktura", "salgsfaktura", "invoices", "sales"),
        expected_headers=_SALES_INVOICE_HEADERS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")
    if len(rows) > MAX_SPREADSHEET_ROWS:
        raise InvalidMigrationDataError(
            f"Filen har {len(rows)} rader, som overstiger grensen på "
            f"{MAX_SPREADSHEET_ROWS} rader per import"
        )

    existing_customers = list(
        await db.scalars(
            select(Party).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.KUNDE,
            )
        )
    )
    cust_by_orgnr: dict[str, Party] = {p.orgnr: p for p in existing_customers if p.orgnr}
    cust_by_name: dict[str, Party] = {_name_key(p.name): p for p in existing_customers}
    planned_orgnrs: set[str] = set()
    planned_names: set[str] = set()

    groups = _group_invoice_rows(rows)
    outcomes: list[SalesInvoiceImportOutcome] = []
    valid_count = 0
    created_count = 0
    issued_count = 0
    payments_recorded_count = 0
    error_count = 0
    grand_net = ZERO
    grand_vat = ZERO
    grand_gross = ZERO

    for group in groups:
        row_nums = tuple(idx for idx, _ in group.rows)
        first_error: str | None = None

        # Collect invoice-level metadata from the first row specifying each field.
        customer_names_seen: list[str] = []
        raw_orgnr = ""
        address = ""
        postal_code = ""
        city = ""
        raw_country = ""
        raw_is_business = ""
        raw_is_private = ""
        raw_invoice_date = ""
        raw_delivery_date = ""
        raw_delivery_place = ""
        raw_due_date = ""
        raw_currency = ""
        raw_exchange_rate = ""
        raw_paid_date = ""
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
            if cname and _name_key(cname) not in {_name_key(c) for c in customer_names_seen}:
                customer_names_seen.append(cname)
            if not raw_orgnr:
                raw_orgnr = _pick(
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
            if not raw_invoice_date:
                raw_invoice_date = _pick(
                    row, "fakturadato", "dato", "invoice_date", "date", "utstedelsesdato"
                )
            if not raw_delivery_date:
                raw_delivery_date = _pick(row, "leveringsdato", "delivery_date")
            if not raw_delivery_place:
                raw_delivery_place = _pick(row, "leveringssted", "delivery_place")
            if not raw_due_date:
                raw_due_date = _pick(row, "forfallsdato", "forfall", "due_date")
            if not raw_currency:
                raw_currency = _pick(row, "valuta", "currency", "currency_code")
            if not raw_exchange_rate:
                raw_exchange_rate = _pick(row, "valutakurs", "kurs", "exchange_rate")
            if not raw_paid_date:
                raw_paid_date = _pick(
                    row,
                    "betalt_dato",
                    "betalingsdato",
                    "innbetalt_dato",
                    "paid_date",
                    "paid_on",
                    "payment_date",
                )
            if not raw_payment_method:
                raw_payment_method = _pick(
                    row, "betalt_via", "betalingsmate", "betalingsmetode", "payment_method"
                )
            if not raw_note:
                raw_note = _pick(row, "notat", "merknad", "note")

        customer_name = customer_names_seen[0] if customer_names_seen else ""
        currency = (raw_currency or "NOK").strip().upper()

        if len(customer_names_seen) > 1:
            first_error = (
                f"fakturanummer {group.ref_label} har ulike kundenavn på ulike rader "
                f"({customer_names_seen[0]} / {customer_names_seen[1]})"
            )
        elif not customer_name:
            first_error = "kundenavn mangler"

        cleaned_orgnr: str | None = None
        if first_error is None and raw_orgnr:
            digits = _clean_orgnr_input(raw_orgnr)
            if digits is None:
                first_error = f"ugyldig organisasjonsnummer: {raw_orgnr!r}"
            else:
                try:
                    cleaned_orgnr = validate_orgnr(digits)
                except InvalidOrgnrError as err:
                    first_error = str(err)

        invoice_date = parse_date(raw_invoice_date) if raw_invoice_date else None
        if first_error is None and invoice_date is None:
            first_error = (
                f"ugyldig fakturadato: {raw_invoice_date!r}"
                if raw_invoice_date
                else "fakturadato mangler"
            )

        delivery_date: date | None = None
        if first_error is None:
            if raw_delivery_date:
                delivery_date = parse_date(raw_delivery_date)
                if delivery_date is None:
                    first_error = f"ugyldig leveringsdato: {raw_delivery_date!r}"
            else:
                delivery_date = invoice_date

        due_date: date | None = None
        if first_error is None and invoice_date is not None:
            if raw_due_date:
                due_date = parse_date(raw_due_date)
                if due_date is None:
                    first_error = f"ugyldig forfallsdato: {raw_due_date!r}"
            else:
                due_date = invoice_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)

        paid_date: date | None = None
        if first_error is None and raw_paid_date:
            paid_date = parse_date(raw_paid_date)
            if paid_date is None:
                first_error = f"ugyldig betalingsdato: {raw_paid_date!r}"

        if first_error is None and currency not in SUPPORTED_CURRENCIES:
            first_error = f"valutaen {currency!r} støttes ikke"

        exchange_rate: Decimal | None = None
        if first_error is None and currency != "NOK" and raw_exchange_rate:
            exchange_rate = _parse_checked_decimal(raw_exchange_rate, max_decimals=8)
            if exchange_rate is None:
                first_error = f"ugyldig valutakurs: {raw_exchange_rate!r}"

        country, country_err = _parse_country_code(raw_country)
        if first_error is None and country_err is not None:
            first_error = country_err
        if first_error is None and len(customer_name) > _SAFT_LONG_TEXT_MAX:
            first_error = f"kundenavnet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(address) > _SAFT_LONG_TEXT_MAX:
            first_error = f"adressen er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(city) > _SAFT_LONG_TEXT_MAX:
            first_error = f"poststedet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(postal_code) > _SAFT_POSTAL_CODE_MAX:
            first_error = f"postnummeret er lengre enn {_SAFT_POSTAL_CODE_MAX} tegn (SAF-T-grense)"

        if first_error is not None or invoice_date is None or country is None:
            error_count += 1
            outcomes.append(
                _sales_error_outcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(group.rows),
                    paid_date=paid_date,
                    message=first_error or "ugyldig fakturarad",
                )
            )
            continue

        effective_date = delivery_date or invoice_date
        buyer_is_business = True
        if raw_is_business:
            low_biz = raw_is_business.strip().lower()
            if low_biz in {"nei", "no", "false", "0", "privat", "privatperson", "forbruker"}:
                buyer_is_business = False
        elif raw_is_private:
            low_priv = raw_is_private.strip().lower()
            if low_priv in {"ja", "yes", "true", "1", "privat", "privatperson", "forbruker"}:
                buyer_is_business = False

        # Parse every invoice line in the group.
        line_inputs: list[LineInput] = []
        preview_lines: list[SalesDocumentLine] = []
        for line_no, (row_idx, row) in enumerate(group.rows, start=1):
            desc = _pick(
                row,
                "beskrivelse",
                "vare",
                "varenavn",
                "tekst",
                "produkt",
                "produktnavn",
                "description",
                "line_description",
                "item",
                "linjetekst",
                "tjeneste",
            )
            if not desc:
                desc = f"Faktura {group.ref_label}" if group.has_explicit_ref else "Salg"

            raw_qty = _pick(row, "antall", "qty", "quantity", "mengde")
            if raw_qty:
                qty = _parse_checked_decimal(raw_qty, max_decimals=6)
                if qty is None:
                    first_error = f"rad {row_idx}: ugyldig antall ({raw_qty!r})"
                    break
            else:
                qty = Decimal("1")

            raw_discount = _pick(
                row, "rabatt", "rabatt_prosent", "discount", "discount_percent", "discount_rate"
            )
            is_fraction_col = bool(row.get("discount_rate")) and not bool(
                row.get("rabatt") or row.get("discount_percent")
            )
            discount_rate = _parse_discount_rate(raw_discount, header_is_fraction=is_fraction_col)
            if discount_rate is None:
                first_error = f"rad {row_idx}: ugyldig rabatt ({raw_discount!r})"
                break

            raw_tax = _pick(
                row,
                "mva",
                "mva_kode",
                "mvakode",
                "mva_sats",
                "mvasats",
                "vat",
                "vat_code",
                "vat_rate",
                "tax_code",
                "tax_rate",
            )
            tax_code, tax_err = _sales_vat_code_for_company(
                raw_tax, company=company, effective_date=effective_date
            )
            if tax_err is not None or tax_code is None:
                first_error = f"rad {row_idx}: {tax_err}"
                break

            try:
                tax_rate = await faktura_service._rate_for(db, company, tax_code, effective_date)
            except LedgerError as err:
                first_error = f"rad {row_idx}: {err}"
                break

            raw_unit_price = _pick(row, "enhetspris", "pris", "pris_eks_mva", "unit_price")
            raw_net_total = _pick(
                row, "netto", "nettobelop", "net_amount", "belop_eks_mva", "eks_mva", "net"
            )
            raw_gross = _pick(
                row,
                "belop",
                "belop_inkl_mva",
                "total",
                "totalbelop",
                "sum",
                "amount",
                "gross_amount",
                "gross",
                "inkl_mva",
                "brutto",
                "bruttobelop",
            )

            if raw_unit_price:
                unit_price = _parse_checked_decimal(raw_unit_price, max_decimals=4, allow_zero=True)
                if unit_price is None:
                    first_error = f"rad {row_idx}: ugyldig enhetspris ({raw_unit_price!r})"
                    break
            elif raw_net_total:
                net_val = _parse_checked_decimal(raw_net_total, max_decimals=2, allow_zero=True)
                if net_val is None:
                    first_error = f"rad {row_idx}: ugyldig nettobeløp ({raw_net_total!r})"
                    break
                denom = qty * (Decimal("1") - discount_rate)
                unit_price = (
                    (net_val / denom).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                    if denom > ZERO
                    else ZERO
                )
            elif raw_gross:
                gross_val = _parse_checked_decimal(raw_gross, max_decimals=2, allow_zero=True)
                if gross_val is None:
                    first_error = f"rad {row_idx}: ugyldig beløp ({raw_gross!r})"
                    break
                unit_price = _derive_unit_price_from_gross(
                    gross_total=gross_val,
                    quantity=qty,
                    discount_rate=discount_rate,
                    vat_rate=tax_rate,
                )
            else:
                first_error = f"rad {row_idx}: beløp eller enhetspris mangler"
                break

            unit_code = _parse_unit_code(_pick(row, "enhet", "unit", "unit_code"))
            line_inputs.append(
                LineInput(
                    description=desc[:500],
                    quantity=qty,
                    unit_price=unit_price,
                    tax_code=tax_code,
                    unit_code=unit_code,
                    discount_rate=discount_rate,
                )
            )
            net_amt = line_net(quantity=qty, unit_price=unit_price, discount_rate=discount_rate)
            option = SALES_TAX_OPTIONS_BY_CODE[tax_code]
            preview_lines.append(
                SalesDocumentLine(
                    line_no=line_no,
                    description=desc[:500],
                    quantity=qty,
                    unit_code=unit_code,
                    unit_price=unit_price,
                    discount_rate=discount_rate,
                    tax_code=tax_code,
                    tax_rate=tax_rate,
                    income_account_number=option.income_account,
                    net_amount=net_amt,
                    vat_amount=posting.compute_tax(net_amt, tax_rate),
                )
            )

        if first_error is not None:
            error_count += 1
            outcomes.append(
                _sales_error_outcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(group.rows),
                    paid_date=paid_date,
                    message=first_error,
                )
            )
            continue

        # Match existing customer by orgnr first, then case-insensitive name.
        matched_party: Party | None = None
        if cleaned_orgnr is not None:
            matched_party = cust_by_orgnr.get(cleaned_orgnr)
        if matched_party is None:
            matched_party = cust_by_name.get(_name_key(customer_name))

        # Build in-memory preview document to compute exact § 5-1-5 totals and compliance.
        resolved_delivery_place = (
            raw_delivery_place
            or (matched_party.city if matched_party and matched_party.city else None)
            or city
            or company.city
            or None
        )
        preview_doc = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            buyer_name=matched_party.name if matched_party else customer_name,
            buyer_orgnr=(
                (matched_party.orgnr or cleaned_orgnr) if matched_party else cleaned_orgnr
            ),
            buyer_address_line=(
                (matched_party.address_line or address or None)
                if matched_party
                else (address or None)
            ),
            buyer_postal_code=(
                (matched_party.postal_code or postal_code or None)
                if matched_party
                else (postal_code or None)
            ),
            buyer_city=((matched_party.city or city or None) if matched_party else (city or None)),
            buyer_country=matched_party.country if matched_party else country,
            buyer_is_business=buyer_is_business,
            delivery_date=delivery_date,
            delivery_place=resolved_delivery_place,
            due_date=due_date,
            currency_code=currency,
            exchange_rate=Decimal("1") if currency == "NOK" else exchange_rate,
            payment_reference_auto=bool(
                company.primary_bank_account is not None
                and getattr(company.primary_bank_account, "ocr_enabled", False)
            ),
            reverse_charge=False,
            seller_name=company.name,
            seller_orgnr=company.orgnr,
        )
        faktura_service._snapshot_seller(preview_doc, company, on=effective_date)
        computed_preview = totals(preview_doc, preview_lines)

        def _preview_err(
            msg: str,
            *,
            r_nums: tuple[int, ...] = row_nums,
            ref: str = group.ref_label,
            c_name: str = customer_name,
            c_orgnr: str | None = cleaned_orgnr,
            inv_date: date = invoice_date,
            d_date: date | None = due_date,
            curr: str = currency,
            l_count: int = len(line_inputs),
            p_date: date | None = paid_date,
            net: Decimal = computed_preview.tax_exclusive,
            vat: Decimal = computed_preview.tax_total,
            gross: Decimal = computed_preview.payable,
        ) -> SalesInvoiceImportOutcome:
            return _sales_error_outcome(
                row_numbers=r_nums,
                invoice_ref=ref,
                customer_name=c_name,
                customer_orgnr=c_orgnr,
                invoice_date=inv_date,
                due_date=d_date,
                currency=curr,
                line_count=l_count,
                paid_date=p_date,
                message=msg,
                net_total=net,
                vat_total=vat,
                gross_total=gross,
            )

        if computed_preview.payable <= ZERO:
            error_count += 1
            outcomes.append(_preview_err("fakturaen har samlet beløp på 0,00 kr"))
            continue

        if dry_run:
            if mode == "utstedt":
                # Check period open + § 5-1 compliance in dry-run without writing.
                period_err = await _check_date_postable_readonly(db, company, invoice_date)
                if period_err is not None:
                    error_count += 1
                    outcomes.append(_preview_err(period_err))
                    continue
                violations = compliance.blocking(
                    compliance.check(preview_doc, preview_lines, today=invoice_date)
                )
                if violations:
                    error_count += 1
                    outcomes.append(_preview_err("; ".join(v.message for v in violations)))
                    continue
                if register_payments and paid_date is not None:
                    as_of = today or faktura_payments.today_in_norway()
                    if paid_date > as_of:
                        error_count += 1
                        outcomes.append(
                            _preview_err(f"betalingsdato {paid_date:%d.%m.%Y} er fram i tid")
                        )
                        continue
                    pay_period_err = await _check_date_postable_readonly(db, company, paid_date)
                    if pay_period_err is not None:
                        error_count += 1
                        outcomes.append(_preview_err(pay_period_err))
                        continue

            if matched_party is not None:
                party_action = "existing"
            elif create_missing_parties:
                is_planned = (cleaned_orgnr is not None and cleaned_orgnr in planned_orgnrs) or (
                    _name_key(customer_name) in planned_names
                )
                party_action = "will_create"
                if not is_planned:
                    if cleaned_orgnr:
                        planned_orgnrs.add(cleaned_orgnr)
                    planned_names.add(_name_key(customer_name))
            else:
                party_action = "inline"

            msg = (
                "klar for utkast"
                if mode == "utkast"
                else (
                    "klar for utstedelse og innbetaling"
                    if register_payments and paid_date is not None
                    else "klar for utstedelse"
                )
            )
            valid_count += 1
            grand_net += computed_preview.tax_exclusive
            grand_vat += computed_preview.tax_total
            grand_gross += computed_preview.payable
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=matched_party.name if matched_party else customer_name,
                    customer_orgnr=matched_party.orgnr if matched_party else cleaned_orgnr,
                    party_action=party_action,
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(line_inputs),
                    net_total=computed_preview.tax_exclusive,
                    vat_total=computed_preview.tax_total,
                    gross_total=computed_preview.payable,
                    paid_date=paid_date,
                    status="preview",
                    message=msg,
                )
            )
            continue

        # Execute inside a per-invoice savepoint so one compliance/period error never
        # aborts valid invoices in the same spreadsheet.
        created_party_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                party = matched_party
                if party is None and create_missing_parties:
                    party = await party_service.create_party(
                        db,
                        company=company,
                        party_type=PartyType.KUNDE,
                        name=customer_name,
                        orgnr=cleaned_orgnr,
                        address_line=address or None,
                        postal_code=postal_code or None,
                        city=city or None,
                        country=country,
                    )
                    created_party_in_sp = party
                    party_action = "created"
                elif party is not None:
                    party_action = "existing"
                else:
                    party_action = "inline"

                draft = await faktura_service.create_draft(
                    db,
                    company=company,
                    party_pk=party.id if party is not None else None,
                    buyer_name=None if party is not None else customer_name,
                    buyer_orgnr=None if party is not None else cleaned_orgnr,
                    buyer_address_line=None if party is not None else (address or None),
                    buyer_postal_code=None if party is not None else (postal_code or None),
                    buyer_city=None if party is not None else (city or None),
                    buyer_country=None if party is not None else country,
                    buyer_is_business=buyer_is_business,
                    delivery_date=delivery_date,
                    delivery_place=resolved_delivery_place,
                    due_date=due_date,
                    order_reference=group.ref_label[:64] if group.has_explicit_ref else None,
                    note=raw_note[:500] if raw_note else None,
                    currency_code=currency,
                    exchange_rate=exchange_rate,
                    lines=line_inputs,
                    today=invoice_date,
                )

                if party is not None:
                    # Fill missing buyer snapshot fields from the spreadsheet without mutating
                    # the stored Party record.
                    updated_snapshot = False
                    if not draft.buyer_orgnr and cleaned_orgnr:
                        draft.buyer_orgnr = cleaned_orgnr
                        updated_snapshot = True
                    if not draft.buyer_address_line and address:
                        draft.buyer_address_line = address
                        updated_snapshot = True
                    if not draft.buyer_postal_code and postal_code:
                        draft.buyer_postal_code = postal_code
                        updated_snapshot = True
                    if not draft.buyer_city and city:
                        draft.buyer_city = city
                        updated_snapshot = True
                    if updated_snapshot:
                        await db.flush()

                doc_totals = totals(draft)
                doc_number: str | None = None
                pay_voucher_id: int | None = None
                pay_voucher_no: str | None = None
                outcome_status = "draft_created"
                outcome_msg = "opprettet som utkast"

                if mode == "utstedt":
                    assert storage is not None  # noqa: S101 - verified above
                    issued = await faktura_service.issue(
                        db,
                        storage,
                        company=company,
                        document_pk=draft.id,
                        user_id=created_by_user_id,
                        today=invoice_date,
                    )
                    doc_number = issued.document_number
                    doc_totals = totals(issued)
                    outcome_status = "issued"
                    outcome_msg = f"utstedt som faktura {doc_number}"

                    if register_payments and paid_date is not None:
                        _, pay_tx = await faktura_payments.register_payment(
                            db,
                            company=company,
                            document_pk=issued.id,
                            paid_on=paid_date,
                            amount=doc_totals.payable,
                            payment_method=_parse_payment_method(raw_payment_method),
                            created_by_user_id=created_by_user_id,
                            today=today,
                        )
                        pay_voucher_id = pay_tx.id
                        pay_voucher_no = pay_tx.transaction_id
                        outcome_status = "issued_and_paid"
                        outcome_msg = (
                            f"utstedt som faktura {doc_number} og betalt (bilag {pay_voucher_no})"
                        )

            # Update in-memory party lookup ONLY after savepoint succeeded.
            if created_party_in_sp is not None:
                if created_party_in_sp.orgnr:
                    cust_by_orgnr[created_party_in_sp.orgnr] = created_party_in_sp
                cust_by_name[_name_key(created_party_in_sp.name)] = created_party_in_sp

            valid_count += 1
            created_count += 1
            if mode == "utstedt":
                issued_count += 1
            if pay_voucher_id is not None:
                payments_recorded_count += 1
            grand_net += doc_totals.tax_exclusive
            grand_vat += doc_totals.tax_total
            grand_gross += doc_totals.payable

            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=draft.buyer_name,
                    customer_orgnr=draft.buyer_orgnr,
                    party_action=party_action,
                    invoice_date=invoice_date,
                    due_date=draft.due_date,
                    currency=draft.currency_code,
                    line_count=len(draft.lines),
                    net_total=doc_totals.tax_exclusive,
                    vat_total=doc_totals.tax_total,
                    gross_total=doc_totals.payable,
                    paid_date=paid_date,
                    status=outcome_status,
                    message=outcome_msg,
                    document_id=draft.id,
                    document_number=doc_number,
                    payment_voucher_id=pay_voucher_id,
                    payment_voucher_no=pay_voucher_no,
                )
            )
        except InvoiceNotCompliantError as err:
            error_count += 1
            outcomes.append(_preview_err("; ".join(v.message for v in err.violations)))
        except (FakturaError, LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(_preview_err(str(err)))

    return SalesInvoiceSpreadsheetImportResult(
        dry_run=dry_run,
        mode=mode,
        total_rows=len(rows),
        total_invoices=len(groups),
        valid_count=valid_count,
        created_count=created_count,
        issued_count=issued_count,
        payments_recorded_count=payments_recorded_count,
        error_count=error_count,
        total_net=grand_net,
        total_vat=grand_vat,
        total_gross=grand_gross,
        invoices=tuple(outcomes),
    )
