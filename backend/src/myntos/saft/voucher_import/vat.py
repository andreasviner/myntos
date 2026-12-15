"""VAT normalization, reverse-charge recovery, and multi-code splitting for SAF-T vouchers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal

from myntos.domain.ledger.chart import INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT
from myntos.domain.mva.codes import MVA_CODES, CodeKind
from myntos.saft.reader import SourceLine, SourceTax
from myntos.saft.voucher_import.types import _BASE_ROUNDING, _SPESIFIKASJON_PREFIXES, ZERO


def vat_home(number: str) -> str:
    """2700 for any output VAT sub-account (270x), 2710 for any input one (271x)."""
    if number.startswith("270"):
        return OUTPUT_VAT_ACCOUNT
    if number.startswith("271"):
        return INPUT_VAT_ACCOUNT
    return number


def split_code(code: str) -> tuple[str, str | None]:
    """``("3", "uttak")`` for Tripletex's ``UTTAK-3``; the code itself otherwise."""
    for prefix, spesifikasjon in _SPESIFIKASJON_PREFIXES:
        if code.upper().startswith(prefix):
            return code[len(prefix) :], spesifikasjon.value
    return code, None


def normalize_standard_tax_code(code: str) -> str:
    """Strip leading zeros from numeric SAF-T standard codes (``"03"`` -> ``"3"``)."""
    cleaned = code.strip()
    if cleaned.isdigit() and len(cleaned) > 1:
        return str(int(cleaned))
    return cleaned


def vat_as_kept(line: SourceLine, file_codes: Mapping[str, str]) -> SourceLine:
    """The line with its VAT as Myntos keeps it, read from what the file wrote.

    Myntos reads a VAT entry's side as its direction (credit is owed, debit is
    deducted) and reports its base. Fiken's files write neither the way that
    reading needs, in three ways, each read back to what Fiken reported:

    - **The base is 0.00 on every entry.** The base is then the line's amount,
      but only where the VAT is the code's rate of that amount to the øre: a
      base that cannot be checked would be a guess on the melding.
    - **The VAT is always a debit**, on a sale as on a purchase. Read as written
      a sale is a deduction: the first Fiken export tried came out with output
      VAT below zero, tens of thousands away from 2700 in a term. On an ordinary
      code the VAT goes the way its line goes, a sale owed and a kreditnota
      taken back, so the amount is put on the line's side. A code with a
      spesifikasjon (Tripletex's ``TILB-1`` and the rest) is left as written,
      because its direction is the spesifikasjon's, not the line's.
    - **A reverse charge is two entries** of the same code on the cost line, the
      VAT as debit (the deduction) and as credit (what is owed), which read as
      written nets to nothing. Myntos keeps one entry with the VAT on the
      purchase's side, and the melding makes both lines of it.

    Tripletex's files do none of this, and their lines come back as they are.
    """
    merged = _reverse_charge_merged(line, file_codes)
    if merged is not None:
        return merged
    alone = len(line.taxes) == 1
    taxes = tuple(
        _reverse_charge_single(
            line,
            _ordinary(line, tax, file_codes, alone=alone),
            file_codes,
            alone=alone,
        )
        for tax in line.taxes
    )
    return line if taxes == line.taxes else replace(line, taxes=taxes)


def _is_rate_of(base: Decimal, percentage: Decimal, vat: Decimal) -> bool:
    return base != ZERO and (
        abs((abs(base) * percentage / 100).quantize(ZERO) - abs(vat)) <= _BASE_ROUNDING
    )


def _base_of(line: SourceLine, tax: SourceTax, vat: Decimal) -> Decimal:
    """The entry's base, or the line's amount when the file gave 0 and the VAT is its rate."""
    if tax.base != ZERO:
        return tax.base
    return abs(line.amount) if _is_rate_of(line.amount, tax.percentage, vat) else ZERO


def _ordinary(
    line: SourceLine, tax: SourceTax, file_codes: Mapping[str, str], *, alone: bool
) -> SourceTax:
    """An ordinary code's entry, its VAT on its line's side and a base of 0 read off the line."""
    stripped, spesifikasjon = split_code(tax.code)
    standard = normalize_standard_tax_code(file_codes.get(tax.code) or stripped)
    known = MVA_CODES.get(standard)
    if spesifikasjon is not None or known is None or known.kind is CodeKind.OMVENDT:
        return tax
    if line.amount == ZERO or min(tax.debit_tax, tax.credit_tax) < ZERO:
        return tax
    if tax.debit_tax and tax.credit_tax:
        return tax
    vat = tax.debit_tax or tax.credit_tax
    # Several codes share their line, so only a lone code's base can be the line.
    base = _base_of(line, tax, vat) if alone else tax.base
    # The VAT is moved only where it is the rate of the base, which says the
    # entry is about this line: a code written on the customer's line instead of
    # the sale's would otherwise be turned into a deduction.
    if not _is_rate_of(base, tax.percentage, vat):
        return tax
    on_debit = line.amount > ZERO
    return replace(
        tax,
        base=base,
        debit_tax=vat if on_debit else ZERO,
        credit_tax=ZERO if on_debit else vat,
    )


def _reverse_charge_single(
    line: SourceLine, tax: SourceTax, file_codes: Mapping[str, str], *, alone: bool
) -> SourceTax:
    """Single-entry reverse charge (Skatteetaten Doc p. 37) mapped to Myntos's internal convention.

    - Deductible reverse charge (81, 83, 86, 88, 91) exports ``0.00`` tax on the
      single basis line because output (2700) and input (2710) VAT net to zero;
      derive the VAT from ``base * percentage / 100`` onto the line's own side.
    - Non-deductible reverse charge (82, 84, 87, 89, 92) exports output VAT on
      ``CreditTaxAmount`` for a debit purchase (and ``DebitTaxAmount`` for a
      credit refund); move it onto the line's own side so ``mva.melding``
      computes the output return line identically to locally posted vouchers.
    """
    stripped, spesifikasjon = split_code(tax.code)
    standard = normalize_standard_tax_code(file_codes.get(tax.code) or stripped)
    known = MVA_CODES.get(standard)
    if spesifikasjon is not None or known is None or known.kind is not CodeKind.OMVENDT:
        return tax
    if line.amount == ZERO or min(tax.debit_tax, tax.credit_tax) < ZERO:
        return tax
    if tax.debit_tax and tax.credit_tax:
        return tax
    on_debit = line.amount > ZERO
    if known.deductible and tax.debit_tax == ZERO and tax.credit_tax == ZERO:
        if tax.percentage <= ZERO:
            return tax
        base = abs(tax.base) if tax.base != ZERO else (abs(line.amount) if alone else ZERO)
        if base == ZERO:
            return tax
        vat = (base * tax.percentage / 100).quantize(ZERO)
        return replace(
            tax,
            base=base,
            debit_tax=vat if on_debit else ZERO,
            credit_tax=ZERO if on_debit else vat,
        )
    if not known.deductible:
        vat = tax.debit_tax or tax.credit_tax
        if vat == ZERO:
            return tax
        base = abs(_base_of(line, tax, vat)) if alone else abs(tax.base)
        if not _is_rate_of(base, tax.percentage, vat):
            return tax
        return replace(
            tax,
            base=base,
            debit_tax=vat if on_debit else ZERO,
            credit_tax=ZERO if on_debit else vat,
        )
    return tax


def _reverse_charge_merged(line: SourceLine, file_codes: Mapping[str, str]) -> SourceLine | None:
    """The two entries of a reverse charge as one, on the purchase's side; None if not one."""
    if len(line.taxes) != 2:
        return None
    first, second = line.taxes
    if (first.code, first.percentage, abs(first.base)) != (
        second.code,
        second.percentage,
        abs(second.base),
    ):
        return None
    known = MVA_CODES.get(
        normalize_standard_tax_code(file_codes.get(first.code) or split_code(first.code)[0])
    )
    if known is None or known.kind is not CodeKind.OMVENDT:
        return None
    owed = [tax.credit_tax for tax in line.taxes if tax.credit_tax and not tax.debit_tax]
    deducted = [tax.debit_tax for tax in line.taxes if tax.debit_tax and not tax.credit_tax]
    if len(owed) != 1 or owed != deducted:
        return None
    vat = owed[0]
    base = abs(_base_of(line, first, vat))
    if base == ZERO:
        return None
    on_debit = line.amount > ZERO
    merged = SourceTax(
        code=first.code,
        percentage=first.percentage,
        base=base,
        debit_tax=vat if on_debit else ZERO,
        credit_tax=ZERO if on_debit else vat,
    )
    return replace(line, taxes=(merged,))


def vat_parts(line: SourceLine) -> list[tuple[Decimal, SourceTax | None]] | None:
    """The line as Myntos posts it: one part per VAT code, each signed as the line is.

    A line with one code, or none, is one part. With several, each code's part
    is its base, and what the bases leave over goes with the largest: a part of
    the line no VAT was calculated on, as on a line with one code whose base is
    less than its amount, or the øre each base was rounded by. The tax
    information is not touched, so the VAT is the file's whatever the shares.
    An entry with neither base nor VAT carries nothing and is left out.

    None when the bases add up to more than the line, or a code would get
    nothing: then the codes are not parts of the line, and how much of it each
    one is cannot be read off the file.
    """
    if len(line.taxes) <= 1:
        return [(line.amount, line.taxes[0] if line.taxes else None)]
    taxes = [tax for tax in line.taxes if tax.base or tax.debit_tax or tax.credit_tax]
    if len(taxes) <= 1:
        return [(line.amount, taxes[0] if taxes else line.taxes[0])]
    shares = [abs(tax.base) for tax in taxes]
    left = abs(line.amount) - sum(shares, ZERO)
    if left < -_BASE_ROUNDING * len(taxes):
        return None
    shares[shares.index(max(shares))] += left
    if any(share <= ZERO for share in shares):
        return None
    sign = 1 if line.amount > ZERO else -1
    return [(sign * share, tax) for share, tax in zip(shares, taxes, strict=True)]
