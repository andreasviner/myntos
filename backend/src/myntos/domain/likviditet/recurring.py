"""Projected NOK gross totals for recurring invoice templates in liquidity forecasts."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.models import RecurringInvoice, SalesDocument, SalesDocumentLine
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Company, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service._common import SEEDED_VAT_RATES_VALID_FROM

logger = logging.getLogger(__name__)


def _build_transient_doc_and_lines(
    company: Company,
    template: RecurringInvoice,
    parsed_lines: list[LineInput],
    tax_codes_by_code: dict[str, TaxCode],
    issue_on: date,
    *,
    exchange_rate: Decimal | None = None,
) -> tuple[SalesDocument, list[SalesDocumentLine]]:
    registered = vatstatus.registered_on(company, issue_on)
    reverse_charge = bool(template.reverse_charge)
    currency_code = (template.currency_code or "NOK").strip().upper()
    transient_doc = SalesDocument(
        reverse_charge=reverse_charge,
        document_discount_rate=template.document_discount_rate,
        document_discount_amount=template.document_discount_amount,
        currency_code=currency_code,
        exchange_rate=exchange_rate if currency_code != "NOK" else Decimal("1"),
    )
    transient_lines: list[SalesDocumentLine] = []
    for idx, item in enumerate(parsed_lines, start=1):
        tax = tax_codes_by_code.get(item.tax_code)
        if reverse_charge:
            rate = ZERO
        elif tax is not None and registered:
            try:
                rate = posting.rate_on(tax, issue_on)
            except posting.PostingError:
                seed = TAX_CODES_BY_CODE.get(item.tax_code)
                if seed is not None and issue_on >= SEEDED_VAT_RATES_VALID_FROM:
                    logger.error("recurring invoice forecast hit missing standard tax rate")
                    rate = seed.rate
                else:
                    rate = ZERO
        else:
            rate = ZERO
        net = faktura_totals.line_net(
            quantity=item.quantity,
            unit_price=item.unit_price,
            discount_rate=item.discount_rate,
        )
        transient_lines.append(
            SalesDocumentLine(
                line_no=idx,
                description=item.description,
                quantity=item.quantity,
                unit_code=item.unit_code,
                unit_price=item.unit_price,
                discount_rate=item.discount_rate,
                tax_code=item.tax_code,
                tax_rate=rate,
                income_account_number=item.income_account_number or "3000",
                net_amount=net,
                vat_amount=quantize_money(net * rate),
            )
        )
    return transient_doc, transient_lines


def _recurring_payable_in_currency(
    company: Company,
    template: RecurringInvoice,
    parsed_lines: list[LineInput],
    tax_codes_by_code: dict[str, TaxCode],
    issue_on: date,
) -> Decimal:
    """Compute exact document-currency gross payable for one occurrence of ``template``."""
    transient_doc, transient_lines = _build_transient_doc_and_lines(
        company, template, parsed_lines, tax_codes_by_code, issue_on
    )
    return quantize_money(faktura_totals.totals(transient_doc, transient_lines).payable)


def _recurring_payable_nok(
    company: Company,
    template: RecurringInvoice,
    parsed_lines: list[LineInput],
    tax_codes_by_code: dict[str, TaxCode],
    issue_on: date,
    *,
    exchange_rate: Decimal | None = None,
) -> Decimal:
    """Compute exact NOK gross payable for one projected occurrence of ``template``.

    For foreign-currency templates, requires a positive ``exchange_rate`` (NOK per
    1 unit of ``template.currency_code``); returns ``ZERO`` rather than adding
    foreign-currency amounts 1:1 as NOK when no rate is available.
    """
    currency_code = (template.currency_code or "NOK").strip().upper()
    if currency_code != "NOK" and (exchange_rate is None or exchange_rate <= ZERO):
        return ZERO
    transient_doc, transient_lines = _build_transient_doc_and_lines(
        company,
        template,
        parsed_lines,
        tax_codes_by_code,
        issue_on,
        exchange_rate=exchange_rate,
    )
    computed = faktura_totals.totals(transient_doc, transient_lines)
    if currency_code == "NOK":
        return quantize_money(computed.payable)
    restated = faktura_totals.nok_restatement(transient_doc, computed)
    if restated is None:
        return ZERO
    return quantize_money(restated.payable_nok)
