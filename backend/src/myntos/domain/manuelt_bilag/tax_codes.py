"""VAT code eligibility and active-rate lookup for manual vouchers."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Company, TaxCode

logger = logging.getLogger(__name__)


def _code_problem(code: str, tax: TaxCode | None, company: Company, day: date) -> str | None:
    if tax is None:
        return f"mva-kode {code} finnes ikke for dette selskapet"
    seed = TAX_CODES_BY_CODE.get(code)
    if seed is None:
        return (
            f"Myntos vet ikke hvordan mva-kode {code} skal føres, og fører den ikke i et "
            "manuelt bilag"
        )
    if seed.vat_only:
        return (
            f"mva-kode {code} er mva betalt ved innførsel, der hele beløpet er avgiften. Den føres "
            "i registeret som «Mva ved innførsel»"
        )
    if seed.reverse_charge and not seed.deductible:
        return (
            f"mva-kode {code} er omvendt avgiftsplikt uten fradrag, der avgiften blir en kostnad "
            "på en linje av sin egen. Den føres i registeret"
        )
    allowed = vatstatus.allowed_tax_codes_on(company, day)
    if allowed is not None and code not in allowed:
        return vatstatus.code_refusal_reason(company, code, day)
    return None


async def usable_tax_codes_with_rates(
    db: AsyncSession, *, company: Company, on: date
) -> list[tuple[TaxCode, Decimal]]:
    """The company's VAT codes and effective rates a manual voucher dated ``on`` may carry.

    Applies the same rules as :func:`_plan`, including requiring an effective
    rate on ``on`` (:func:`posting.rate_on`), so listing manual vouchers never
    crashes when a code lacks historical coverage (for example pre-2022 years
    where positive standard rates are clamped to 2022-01-01). If a seeded
    standard code lacks a rate inside an open financial year where a standard
    rate should exist (``on >= _seeded_tax_rate_valid_from(earliest, seed.rate)``),
    logs a zero-PII ERROR so ``/drift/`` surfaces the broken rate table while
    the page stays usable.
    """
    earliest_year = await ledger_service.first_financial_year_for(db, company.id)
    found = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
            .order_by(TaxCode.id)
        )
    )
    usable: list[tuple[TaxCode, Decimal]] = []
    missing_seeded_rate = False
    for tax in found:
        if _code_problem(tax.code, tax, company, on) is not None:
            continue
        try:
            rate = posting.rate_on(tax, on)
        except posting.PostingError:
            seed = TAX_CODES_BY_CODE.get(tax.code)
            if (
                seed is not None
                and earliest_year is not None
                and on >= ledger_service._seeded_tax_rate_valid_from(earliest_year, seed.rate)
            ):
                missing_seeded_rate = True
            continue
        usable.append((tax, rate))
    if missing_seeded_rate:
        logger.error("standard tax code missing active rate on open financial year")
    return usable


async def usable_tax_codes(db: AsyncSession, *, company: Company, on: date) -> list[TaxCode]:
    """The company's VAT codes a manual voucher dated ``on`` may carry.

    The same rules the review applies, so the page offers nothing the review
    would refuse (docs/frontend-conventions.md: don't warn where you can decide).
    """
    return [tax for tax, _ in await usable_tax_codes_with_rates(db, company=company, on=on)]
