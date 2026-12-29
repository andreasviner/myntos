"""Sales invoices CSV and Excel (``.xlsx``) importer (drafts, issued invoices, and payments)."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import has_active_tx_locks, has_uncommitted_writes, run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import compliance
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.errors import FakturaError, InvoiceNotCompliantError
from myntos.domain.faktura.models import (
    SUPPORTED_CURRENCIES,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.service._common import (
    _MAX_MONEY_AMOUNT,
    _MAX_QUANTITY,
    _MAX_UNIT_PRICE,
)
from myntos.domain.faktura.totals import line_net, nok_restatement, totals
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.skatt_ekstra._common import (
    PostIoCompanyVerifier,
    parse_tabular_rows,
    reload_open_company,
)
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.regneark_import._sales_helpers import (
    SalesInvoiceImportOutcome as SalesInvoiceImportOutcome,
)
from myntos.domain.skatt_ekstra.regneark_import._sales_helpers import (
    SalesInvoiceSpreadsheetImportResult as SalesInvoiceSpreadsheetImportResult,
)
from myntos.domain.skatt_ekstra.regneark_import._sales_helpers import (
    _commit_invoice_uninterruptible,
    _delete_blobs_uninterruptible,
    _extract_and_validate_group_header,
    _group_invoice_rows,
    _prefetch_sales_fx_and_logo,
    _sales_error_outcome,
    _sales_vat_code_for_company,
)
from myntos.domain.skatt_ekstra.regneark_import.common import (
    _check_date_postable_readonly,
    _derive_unit_price_from_gross,
    _name_key,
    _parse_checked_decimal,
    _parse_discount_rate,
    _parse_payment_method,
    _parse_unit_code,
    _pick,
    _validate_raw_spreadsheet,
)
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _PRICE_QUANT,
    _SALES_INVOICE_HEADERS,
    MAX_SPREADSHEET_ROWS,
)
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage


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
    post_io_verify: PostIoCompanyVerifier | None = None,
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
        max_rows=MAX_SPREADSHEET_ROWS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")
    if len(rows) > MAX_SPREADSHEET_ROWS:
        raise InvalidMigrationDataError(
            f"Filen har {len(rows)} rader, som overstiger grensen på "
            f"{MAX_SPREADSHEET_ROWS} rader per import"
        )

    groups = _group_invoice_rows(rows)

    # Pre-load optional company logo and distinct foreign-currency Norges Bank
    # rates ONCE outside DB locks (including dry-run in mode="utstedt" so
    # preview matches real issuing when Norges Bank auto-fetch applies).
    company_id = company.id
    pre_logo: logo_service.LogoImage | None = None
    prefetched_fx_by_key: dict[tuple[str, date], norgesbank.Rate | None] = {}
    if mode == "utstedt":
        pre_logo, prefetched_fx_by_key = await _prefetch_sales_fx_and_logo(
            db, None if dry_run else storage, company=company, groups=groups
        )
        company = await reload_open_company(
            db, company_id=company_id, lock=False, post_io_verify=post_io_verify
        )
    company_city = company.city
    company_ocr_enabled = bool(
        company.primary_bank_account is not None
        and getattr(company.primary_bank_account, "ocr_enabled", False)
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

    # Commit each issued invoice immediately when the caller did not open an
    # enclosing write/savepoint transaction so DocumentSeries, Journal(SALG),
    # and Journal(B) FOR UPDATE locks are released after every single invoice
    # instead of pinned across up to 500 sequential R2 PDF PUTs.
    can_commit_per_invoice = (
        mode == "utstedt"
        and not dry_run
        and not db.in_nested_transaction()
        and not has_uncommitted_writes(db)
        and not has_active_tx_locks(db)
    )

    outcomes: list[SalesInvoiceImportOutcome] = []
    valid_count = 0
    created_count = 0
    issued_count = 0
    payments_recorded_count = 0
    error_count = 0
    grand_net = ZERO
    grand_vat = ZERO
    grand_gross = ZERO
    valid_currencies: set[str] = set()
    grand_net_nok = ZERO
    grand_vat_nok = ZERO
    grand_gross_nok = ZERO
    all_have_nok = True
    batch_uploaded_pdf_keys: list[str] = []
    inflight_pdf_keys: list[str] = []

    try:
        for group in groups:
            row_nums = tuple(idx for idx, _ in group.rows)
            hdr = _extract_and_validate_group_header(group)
            first_error = hdr.error
            customer_name = hdr.customer_name
            cleaned_orgnr = hdr.cleaned_orgnr
            address = hdr.address
            postal_code = hdr.postal_code
            city = hdr.city
            country = hdr.country
            raw_is_business = hdr.raw_is_business
            raw_is_private = hdr.raw_is_private
            invoice_date = hdr.invoice_date
            delivery_date = hdr.delivery_date
            raw_delivery_place = hdr.raw_delivery_place
            due_date = hdr.due_date
            currency = hdr.currency
            exchange_rate = hdr.exchange_rate
            paid_date = hdr.paid_date
            raw_payment_method = hdr.raw_payment_method
            raw_note = hdr.raw_note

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
                    qty = _parse_checked_decimal(raw_qty, max_decimals=6, max_value=_MAX_QUANTITY)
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
                discount_rate = _parse_discount_rate(
                    raw_discount, header_is_fraction=is_fraction_col
                )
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
                    tax_rate = await faktura_service._rate_for(
                        db, company, tax_code, effective_date
                    )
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
                    unit_price = _parse_checked_decimal(
                        raw_unit_price,
                        max_decimals=4,
                        allow_zero=True,
                        max_value=_MAX_UNIT_PRICE,
                    )
                    if unit_price is None:
                        first_error = f"rad {row_idx}: ugyldig enhetspris ({raw_unit_price!r})"
                        break
                elif raw_net_total:
                    net_val = _parse_checked_decimal(
                        raw_net_total,
                        max_decimals=2,
                        allow_zero=True,
                        max_value=_MAX_MONEY_AMOUNT,
                    )
                    if net_val is None:
                        first_error = f"rad {row_idx}: ugyldig nettobeløp ({raw_net_total!r})"
                        break
                    denom = qty * (Decimal("1") - discount_rate)
                    if denom > ZERO:
                        raw_unit_p = net_val / denom
                        if not raw_unit_p.is_finite() or raw_unit_p > _MAX_UNIT_PRICE:
                            first_error = f"rad {row_idx}: beløpet er for stort"
                            break
                        unit_price = raw_unit_p.quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                        if unit_price > _MAX_UNIT_PRICE:
                            first_error = f"rad {row_idx}: beløpet er for stort"
                            break
                    else:
                        unit_price = ZERO
                elif raw_gross:
                    gross_val = _parse_checked_decimal(
                        raw_gross,
                        max_decimals=2,
                        allow_zero=True,
                        max_value=_MAX_MONEY_AMOUNT,
                    )
                    if gross_val is None:
                        first_error = f"rad {row_idx}: ugyldig beløp ({raw_gross!r})"
                        break
                    try:
                        unit_price = _derive_unit_price_from_gross(
                            gross_total=gross_val,
                            quantity=qty,
                            discount_rate=discount_rate,
                            vat_rate=tax_rate,
                        )
                    except (ValueError, InvalidOperation):
                        first_error = f"rad {row_idx}: beløpet er for stort"
                        break
                else:
                    first_error = f"rad {row_idx}: beløp eller enhetspris mangler"
                    break

                unit_code = _parse_unit_code(_pick(row, "enhet", "unit", "unit_code"))
                if qty * unit_price * (Decimal("1") - discount_rate) > _MAX_MONEY_AMOUNT:
                    first_error = f"rad {row_idx}: beløpet er for stort"
                    break
                try:
                    net_amt = line_net(
                        quantity=qty, unit_price=unit_price, discount_rate=discount_rate
                    )
                    vat_amt = posting.compute_tax(net_amt, tax_rate)
                except (InvalidOperation, posting.PostingError):
                    first_error = f"rad {row_idx}: beløpet er for stort"
                    break
                if net_amt > _MAX_MONEY_AMOUNT:
                    first_error = f"rad {row_idx}: beløpet er for stort"
                    break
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
                        vat_amount=vat_amt,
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
                or company_city
                or None
            )
            prefetched_fx = (
                prefetched_fx_by_key.get((currency, invoice_date))
                if (
                    mode == "utstedt"
                    and currency != "NOK"
                    and currency in SUPPORTED_CURRENCIES
                    and exchange_rate is None
                )
                else None
            )
            preview_exchange_rate = (
                Decimal("1")
                if currency == "NOK"
                else (
                    exchange_rate
                    if exchange_rate is not None
                    else (prefetched_fx.kroner_per_unit if prefetched_fx is not None else None)
                )
            )
            preview_exchange_rate_date = (
                prefetched_fx.quoted_on
                if (currency != "NOK" and exchange_rate is None and prefetched_fx is not None)
                else None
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
                buyer_city=(
                    (matched_party.city or city or None) if matched_party else (city or None)
                ),
                buyer_country=matched_party.country if matched_party else country,
                buyer_is_business=buyer_is_business,
                delivery_date=delivery_date,
                delivery_place=resolved_delivery_place,
                due_date=due_date,
                currency_code=currency,
                exchange_rate=preview_exchange_rate,
                exchange_rate_date=preview_exchange_rate_date,
                payment_reference_auto=company_ocr_enabled,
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
            if computed_preview.payable > _MAX_MONEY_AMOUNT:
                error_count += 1
                outcomes.append(_preview_err("beløpet er for stort"))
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
                    is_planned = (
                        cleaned_orgnr is not None and cleaned_orgnr in planned_orgnrs
                    ) or (_name_key(customer_name) in planned_names)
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
                valid_currencies.add(currency)
                grand_net += computed_preview.tax_exclusive
                grand_vat += computed_preview.tax_total
                grand_gross += computed_preview.payable
                if currency == "NOK":
                    grand_net_nok += computed_preview.tax_exclusive
                    grand_vat_nok += computed_preview.tax_total
                    grand_gross_nok += computed_preview.payable
                elif preview_doc.exchange_rate is not None:
                    preview_nok = nok_restatement(preview_doc, computed_preview)
                    if preview_nok is not None:
                        grand_net_nok += preview_nok.tax_exclusive_nok
                        grand_vat_nok += preview_nok.tax_total_nok
                        grand_gross_nok += preview_nok.payable_nok
                    else:
                        all_have_nok = False
                else:
                    all_have_nok = False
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

            # Re-verify live auth & open company with populate_existing before each
            # per-invoice commit window (lock-free so faktura_service.issue starts
            # with zero carried-over locks, and outside the per-row LedgerError
            # catch so a closed company or revoked session/key aborts immediately).
            if can_commit_per_invoice:
                company = await reload_open_company(
                    db, company_id=company_id, lock=False, post_io_verify=post_io_verify
                )

            # Execute inside a per-invoice savepoint so one compliance/period error never
            # aborts valid invoices in the same spreadsheet.
            created_party_in_sp: Party | None = None
            inflight_pdf_keys = []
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
                        for attr, val in (
                            ("buyer_orgnr", cleaned_orgnr),
                            ("buyer_address_line", address),
                            ("buyer_postal_code", postal_code),
                            ("buyer_city", city),
                        ):
                            if not getattr(draft, attr) and val:
                                setattr(draft, attr, val)
                                updated_snapshot = True
                        if updated_snapshot:
                            await db.flush()

                    final_doc = draft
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
                            prefetched_fx=prefetched_fx,
                            preloaded_logo=pre_logo,
                            preloaded_attachment_bytes={},
                            uploaded_keys=inflight_pdf_keys,
                        )
                        final_doc = issued
                        doc_number = issued.document_number
                        doc_totals = totals(issued)
                        outcome_status = "issued"
                        outcome_msg = f"utstedt som faktura {doc_number}"

                        if register_payments and paid_date is not None:
                            is_fx = issued.currency_code != "NOK"
                            nok_totals = nok_restatement(issued, doc_totals) if is_fx else None
                            _, pay_tx = await faktura_payments.register_payment(
                                db,
                                company=company,
                                document_pk=issued.id,
                                paid_on=paid_date,
                                amount=None if is_fx else doc_totals.payable,
                                paid_nok=nok_totals.payable_nok if nok_totals is not None else None,
                                settled_foreign_amount=doc_totals.payable if is_fx else None,
                                payment_method=_parse_payment_method(raw_payment_method),
                                created_by_user_id=created_by_user_id,
                                today=today,
                            )
                            pay_voucher_id = pay_tx.id
                            pay_voucher_no = pay_tx.transaction_id
                            outcome_status = "issued_and_paid"
                            outcome_msg = (
                                f"utstedt som faktura {doc_number} og betalt "
                                f"(bilag {pay_voucher_no})"
                            )

                # Snapshot outcome attributes before committing per-invoice so locks
                # on DocumentSeries / Journal(SALG) / Journal(B) release immediately.
                outcome_buyer_name = draft.buyer_name
                outcome_buyer_orgnr = draft.buyer_orgnr
                outcome_due_date = draft.due_date
                outcome_currency = draft.currency_code
                outcome_line_count = len(draft.lines)
                outcome_doc_id = draft.id
                final_currency = final_doc.currency_code
                final_exchange_rate = final_doc.exchange_rate
                final_doc_nok = (
                    nok_restatement(final_doc, doc_totals)
                    if final_currency != "NOK" and final_exchange_rate is not None
                    else None
                )

                if can_commit_per_invoice:
                    await _commit_invoice_uninterruptible(db, inflight_pdf_keys)
                else:
                    batch_uploaded_pdf_keys.extend(inflight_pdf_keys)
                    inflight_pdf_keys.clear()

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
                valid_currencies.add(final_currency)
                grand_net += doc_totals.tax_exclusive
                grand_vat += doc_totals.tax_total
                grand_gross += doc_totals.payable
                if final_currency == "NOK":
                    grand_net_nok += doc_totals.tax_exclusive
                    grand_vat_nok += doc_totals.tax_total
                    grand_gross_nok += doc_totals.payable
                elif final_doc_nok is not None:
                    grand_net_nok += final_doc_nok.tax_exclusive_nok
                    grand_vat_nok += final_doc_nok.tax_total_nok
                    grand_gross_nok += final_doc_nok.payable_nok
                else:
                    all_have_nok = False

                outcomes.append(
                    SalesInvoiceImportOutcome(
                        row_numbers=row_nums,
                        invoice_ref=group.ref_label,
                        customer_name=outcome_buyer_name,
                        customer_orgnr=outcome_buyer_orgnr,
                        party_action=party_action,
                        invoice_date=invoice_date,
                        due_date=outcome_due_date,
                        currency=outcome_currency,
                        line_count=outcome_line_count,
                        net_total=doc_totals.tax_exclusive,
                        vat_total=doc_totals.tax_total,
                        gross_total=doc_totals.payable,
                        paid_date=paid_date,
                        status=outcome_status,
                        message=outcome_msg,
                        document_id=outcome_doc_id,
                        document_number=doc_number,
                        payment_voucher_id=pay_voucher_id,
                        payment_voucher_no=pay_voucher_no,
                    )
                )
            except InvoiceNotCompliantError as err:
                if can_commit_per_invoice and db.in_transaction():
                    await run_uninterruptible(db.commit())
                if storage is not None and inflight_pdf_keys:
                    await _delete_blobs_uninterruptible(storage, inflight_pdf_keys)
                    inflight_pdf_keys.clear()
                error_count += 1
                outcomes.append(_preview_err("; ".join(v.message for v in err.violations)))
            except (FakturaError, LedgerError, posting.PostingError) as err:
                if can_commit_per_invoice and db.in_transaction():
                    await run_uninterruptible(db.commit())
                if storage is not None and inflight_pdf_keys:
                    await _delete_blobs_uninterruptible(storage, inflight_pdf_keys)
                    inflight_pdf_keys.clear()
                error_count += 1
                outcomes.append(_preview_err(str(err)))
    except BaseException:
        orphan_keys = [*batch_uploaded_pdf_keys, *inflight_pdf_keys]
        if storage is not None and orphan_keys:
            await bilag_service.cleanup_orphan_blobs(db, storage, orphan_keys)
        raise

    # Never sum raw amounts across incompatible currencies (e.g. NOK + EUR).
    if len(valid_currencies) <= 1:
        res_net, res_vat, res_gross = grand_net, grand_vat, grand_gross
    elif all_have_nok:
        res_net, res_vat, res_gross = grand_net_nok, grand_vat_nok, grand_gross_nok
    else:
        res_net, res_vat, res_gross = ZERO, ZERO, ZERO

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
        total_net=res_net,
        total_vat=res_vat,
        total_gross=res_gross,
        invoices=tuple(outcomes),
    )
