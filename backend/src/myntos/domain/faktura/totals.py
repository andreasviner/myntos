"""Line arithmetic, document discounts, and the VAT breakdown § 5-1-5 asks for.

Pure functions over the models -- no session, no I/O -- so the arithmetic that
decides what a customer is billed is testable on its own and cannot differ
between the PDF, the XML and the ledger posting. All three call this.

The breakdown is the point. § 5-1-5 requires avgiftspliktig, avgiftsfritt and
unntatt omsetning to appear **each for itself and summed separately**, and the
same where different rates are used. That is one grouping -- by VAT category and
rate -- and it happens to be exactly the ``TaxSubtotal`` structure EN 16931 wants,
so the Norwegian regulation and the European standard are satisfied by the same
computation rather than by two that could disagree.

Document-level discounts (either a percentage fraction or a fixed net NOK amount
ex VAT) are allocated across VAT breakdown buckets before computing VAT, so each
bucket's ``TaxableAmount`` equals ``sum(line.net_amount) - bucket_allowance``,
matching EN 16931 BR-S-08/BR-CO-11/BR-CO-13/BR-CO-14/BR-CO-15 and Peppol BIS
Billing 3.0 to the exact øre.

Rounding follows the ledger's rule (:mod:`myntos.domain.ledger.posting`): half
away from zero, at øre. VAT is computed **per breakdown group, from the summed
basis**, not per line and then added up.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from myntos.domain.faktura.models import SalesDocument, SalesDocumentLine
from myntos.domain.faktura.vat import VatCategory, VatTreatment, category_for, percent
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money


@dataclass(frozen=True)
class TaxSubtotal:
    """One row of the VAT breakdown: a category, a rate, and what falls under it."""

    category: VatCategory
    rate: Decimal
    reason: str | None
    taxable_amount: Decimal
    tax_amount: Decimal

    @property
    def percent(self) -> Decimal:
        """The rate as the percentage a document shows."""
        return percent(self.rate)


@dataclass(frozen=True)
class DocumentAllowance:
    """One document-level discount bucket per VAT category and rate.

    Emitted as a document-level ``cac:AllowanceCharge`` (``ChargeIndicator=false``)
    in UBL 2.1 / EHF. ``base_amount`` and ``percent_factor`` are populated only
    for percentage document discounts so PEPPOL-EN16931-R040 holds cleanly.
    """

    category: VatCategory
    rate: Decimal
    amount: Decimal
    base_amount: Decimal | None = None
    percent_factor: Decimal | None = None

    @property
    def tax_percent(self) -> Decimal:
        """The VAT category rate as a percentage."""
        return percent(self.rate)


@dataclass(frozen=True)
class DocumentTotals:
    """What the foot of the document says."""

    # Sum of the line net amounts (EN 16931 BT-106).
    line_total: Decimal
    # Net of VAT after document-level allowances (BT-109).
    tax_exclusive: Decimal
    tax_total: Decimal
    tax_inclusive: Decimal
    payable: Decimal
    subtotals: list[TaxSubtotal]
    # Sum of document-level allowances ex VAT (EN 16931 BT-107).
    allowance_total: Decimal = ZERO
    allowances: tuple[DocumentAllowance, ...] = ()


def line_net(*, quantity: Decimal, unit_price: Decimal, discount_rate: Decimal = ZERO) -> Decimal:
    """The net amount for one line, rounded to øre.

    The discount is applied to the extended amount rather than to the unit price:
    discounting the price first and then multiplying rounds twice, and the second
    rounding is applied to a number the customer never sees.
    """
    gross_of_discount = quantity * unit_price
    net = quantize_money(gross_of_discount * (Decimal(1) - discount_rate))
    return net.copy_abs() if net == ZERO else net


def allocate_amount(
    total_to_allocate: Decimal,
    weights: Sequence[Decimal],
    *,
    caps: Sequence[Decimal] | None = None,
) -> list[Decimal]:
    """Deterministically distribute ``total_to_allocate`` across ``weights`` in whole øre.

    Uses largest-remainder allocation over positive weights so that:
    - every share is non-negative and never exceeds its cap (when ``caps`` is given),
    - ``sum(shares) == total_to_allocate`` to the exact øre whenever
      ``total_to_allocate <= sum(positive caps)``.
    """
    n = len(weights)
    if n == 0 or total_to_allocate <= ZERO:
        return [ZERO] * n

    if caps is not None and len(caps) != n:
        raise ValueError("caps length must match weights length")
    target_requested = quantize_money(total_to_allocate)
    if target_requested <= ZERO:
        return [ZERO] * n

    effective_caps = (
        [max(ZERO, cap.quantize(ORE, rounding=ROUND_DOWN)) for cap in caps]
        if caps is not None
        else [target_requested] * n
    )
    active = [idx for idx in range(n) if weights[idx] > ZERO and effective_caps[idx] > ZERO]
    if not active:
        return [ZERO] * n

    max_allocatable = sum((effective_caps[idx] for idx in active), start=ZERO)
    target = min(target_requested, max_allocatable)
    if target <= ZERO:
        return [ZERO] * n

    # Water-fill any buckets that hit their cap so the remaining amount is
    # distributed proportionally across uncapped buckets in <= n rounds.
    result = [ZERO] * n
    remaining_target = target
    while active and remaining_target > ZERO:
        active_weight = sum((weights[idx] for idx in active), start=ZERO)
        saturated = [
            idx
            for idx in active
            if remaining_target * weights[idx] / active_weight >= effective_caps[idx]
        ]
        if not saturated:
            break
        for idx in saturated:
            result[idx] = effective_caps[idx]
            remaining_target -= effective_caps[idx]
        saturated_set = set(saturated)
        active = [idx for idx in active if idx not in saturated_set]

    if not active or remaining_target <= ZERO:
        return result

    active_weight = sum((weights[idx] for idx in active), start=ZERO)
    remainders: list[tuple[Decimal, int]] = []
    floored_sum = ZERO
    for idx in active:
        exact = remaining_target * weights[idx] / active_weight
        floored = exact.quantize(ORE, rounding=ROUND_DOWN)
        result[idx] = floored
        floored_sum += floored
        remainders.append((exact - floored, idx))

    remaining_ore = int((remaining_target - floored_sum) / ORE)
    if remaining_ore > 0:
        # Sort by highest fractional remainder first; tie-break by earliest index
        # so the distribution is identical across runs and Python processes.
        for _rem, idx in sorted(remainders, key=lambda pair: (-pair[0], pair[1]))[:remaining_ore]:
            result[idx] += ORE
    return result


def _treatment(document: SalesDocument, line: SalesDocumentLine) -> VatTreatment:
    return category_for(line.tax_code, reverse_charge=document.reverse_charge)


def _document_discount_rate(document: SalesDocument) -> Decimal:
    rate = getattr(document, "document_discount_rate", None)
    return rate if rate is not None else ZERO


def _document_discount_amount(document: SalesDocument) -> Decimal:
    amount = getattr(document, "document_discount_amount", None)
    return amount if amount is not None else ZERO


def _breakdown_with_allowances(
    document: SalesDocument, lines: Iterable[SalesDocumentLine]
) -> tuple[list[TaxSubtotal], list[DocumentAllowance]]:
    """Compute sorted VAT subtotals and matching document-level allowances."""
    groups: dict[tuple[str, Decimal], list[SalesDocumentLine]] = {}
    reason_sets: dict[tuple[str, Decimal], set[str]] = {}
    for line in lines:
        treatment = _treatment(document, line)
        # A reverse-charged or exempt line carries no rate on the document even
        # if the underlying supply has one; the rate that is *charged* is what a
        # breakdown row reports.
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        key = (treatment.category.value, rate)
        groups.setdefault(key, []).append(line)
        if treatment.reason:
            reason_sets.setdefault(key, set()).add(treatment.reason)

    ordered_keys = sorted(groups.keys(), key=lambda pair: (pair[0], pair[1]))
    bases = [sum((line.net_amount for line in groups[key]), start=ZERO) for key in ordered_keys]

    doc_rate = _document_discount_rate(document)
    doc_amount = _document_discount_amount(document)

    bucket_allowances: list[Decimal]
    if doc_rate > ZERO:
        bucket_allowances = [
            quantize_money(basis * doc_rate) if basis > ZERO else ZERO for basis in bases
        ]
    elif doc_amount > ZERO:
        bucket_allowances = allocate_amount(doc_amount, bases, caps=bases)
    else:
        bucket_allowances = [ZERO] * len(ordered_keys)

    subtotals: list[TaxSubtotal] = []
    allowances: list[DocumentAllowance] = []
    for key, basis, allowance_amt in zip(ordered_keys, bases, bucket_allowances, strict=True):
        category_code, rate = key
        category = VatCategory(category_code)
        taxable = basis - allowance_amt
        # Sort distinct exemption reasons so mixing two codes in the same
        # EN 16931 category (e.g. code "0" and code "6" under category "E")
        # preserves both statutory explanations independent of line order.
        distinct_reasons = sorted(reason_sets.get(key, ()))
        combined_reason = " ".join(distinct_reasons) if distinct_reasons else None
        subtotals.append(
            TaxSubtotal(
                category=category,
                rate=rate,
                reason=combined_reason,
                taxable_amount=taxable,
                # From the summed net taxable basis after document allowance,
                # not from the lines' own vat_amount.
                tax_amount=quantize_money(taxable * rate),
            )
        )
        if allowance_amt > ZERO:
            allowances.append(
                DocumentAllowance(
                    category=category,
                    rate=rate,
                    amount=allowance_amt,
                    base_amount=basis if doc_rate > ZERO else None,
                    percent_factor=percent(doc_rate) if doc_rate > ZERO else None,
                )
            )
    return subtotals, allowances


@dataclass(frozen=True)
class NokSubtotal:
    """One § 5-1-5 VAT breakdown bucket restated in NOK (§ 5-1-1 nr. 6)."""

    category: VatCategory
    rate: Decimal
    taxable_amount_nok: Decimal
    tax_amount_nok: Decimal


@dataclass(frozen=True)
class NokTotals:
    """NOK equivalents of a document's totals, balanced for GL posting and EHF.

    ``tax_total_nok`` is the exact sum of the restated VAT buckets, matching
    both GL account 2700 and the second ``cac:TaxTotal`` in Peppol BIS 3.0.
    Any 0.01 kr rounding gap between ``round(payable * rate)`` and
    ``sum(taxable_nok) + tax_total_nok`` is absorbed deterministically into the
    largest taxable bucket so ``tax_exclusive_nok + tax_total_nok == payable_nok``
    and the double entry balances to the exact øre.
    """

    exchange_rate: Decimal
    tax_exclusive_nok: Decimal
    tax_total_nok: Decimal
    payable_nok: Decimal
    subtotals: tuple[NokSubtotal, ...]


def effective_exchange_rate(document: SalesDocument) -> Decimal | None:
    """NOK per unit of ``document.currency_code``, or ``None`` if unset on an FX draft."""
    currency = (getattr(document, "currency_code", None) or "NOK").upper()
    if currency == "NOK":
        return Decimal("1")
    rate = getattr(document, "exchange_rate", None)
    return rate if isinstance(rate, Decimal) else None


def nok_restatement(
    document: SalesDocument, computed: DocumentTotals | None = None
) -> NokTotals | None:
    """Restate ``document`` totals and VAT buckets in NOK using the locked exchange rate.

    Returns ``None`` only when ``document`` is in a foreign currency and carries
    no positive ``exchange_rate`` yet (an unpriced draft before issue).
    """
    doc_totals = computed if computed is not None else totals(document)
    currency = (getattr(document, "currency_code", None) or "NOK").upper()
    rate = effective_exchange_rate(document)
    if rate is None or rate <= ZERO:
        return None

    if currency == "NOK":
        return NokTotals(
            exchange_rate=Decimal("1"),
            tax_exclusive_nok=doc_totals.tax_exclusive,
            tax_total_nok=doc_totals.tax_total,
            payable_nok=doc_totals.payable,
            subtotals=tuple(
                NokSubtotal(
                    category=sub.category,
                    rate=sub.rate,
                    taxable_amount_nok=sub.taxable_amount,
                    tax_amount_nok=sub.tax_amount,
                )
                for sub in doc_totals.subtotals
            ),
        )

    taxables_nok = [quantize_money(sub.taxable_amount * rate) for sub in doc_totals.subtotals]
    taxes_nok = [quantize_money(sub.tax_amount * rate) for sub in doc_totals.subtotals]
    tax_total_nok = sum(taxes_nok, start=ZERO)
    target_gross_nok = quantize_money(doc_totals.payable * rate)
    raw_taxable_sum = sum(taxables_nok, start=ZERO)
    diff = target_gross_nok - (raw_taxable_sum + tax_total_nok)

    if diff != ZERO and taxables_nok:
        # Absorb the rounding øre onto the largest taxable bucket that can hold
        # it without turning negative or zeroing out a bucket that carries
        # positive VAT (zeroing a VAT-bearing bucket leaves _build_voucher with
        # no revenue line to carry that bucket's output VAT), and never onto a
        # zero-basis bucket (whose zero-weight lines cannot receive an allocation
        # in _build_voucher, which would leave the posted voucher unbalanced).
        candidates = [
            (taxables_nok[idx], doc_totals.subtotals[idx].taxable_amount, -idx, idx)
            for idx in range(len(taxables_nok))
            if doc_totals.subtotals[idx].taxable_amount > ZERO
            and (
                taxables_nok[idx] + diff > ZERO
                or (taxes_nok[idx] == ZERO and taxables_nok[idx] + diff >= ZERO)
            )
        ]
        if candidates:
            _, _, _, target_idx = max(candidates)
            taxables_nok[target_idx] += diff

    tax_exclusive_nok = sum(taxables_nok, start=ZERO)
    payable_nok = tax_exclusive_nok + tax_total_nok
    nok_subtotals = tuple(
        NokSubtotal(
            category=sub.category,
            rate=sub.rate,
            taxable_amount_nok=taxable_nok,
            tax_amount_nok=tax_nok,
        )
        for sub, taxable_nok, tax_nok in zip(
            doc_totals.subtotals, taxables_nok, taxes_nok, strict=True
        )
    )
    return NokTotals(
        exchange_rate=rate,
        tax_exclusive_nok=tax_exclusive_nok,
        tax_total_nok=tax_total_nok,
        payable_nok=payable_nok,
        subtotals=nok_subtotals,
    )


def totals(
    document: SalesDocument, lines: Iterable[SalesDocumentLine] | None = None
) -> DocumentTotals:
    """Everything the foot of the document and the ledger posting need."""
    rows = list(lines if lines is not None else document.lines)
    line_total = sum((line.net_amount for line in rows), start=ZERO)
    subtotals, allowances = _breakdown_with_allowances(document, rows)
    allowance_total = sum((item.amount for item in allowances), start=ZERO)
    tax_exclusive = line_total - allowance_total
    tax_total = sum((subtotal.tax_amount for subtotal in subtotals), start=ZERO)
    tax_inclusive = tax_exclusive + tax_total
    return DocumentTotals(
        line_total=line_total,
        tax_exclusive=tax_exclusive,
        tax_total=tax_total,
        tax_inclusive=tax_inclusive,
        payable=tax_inclusive,
        subtotals=subtotals,
        allowance_total=allowance_total,
        allowances=tuple(allowances),
    )
