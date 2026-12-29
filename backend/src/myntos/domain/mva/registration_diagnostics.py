"""Diagnostic breakdown of excluded 12-month revenue and external prior-turnover attestation.

Keeps :mod:`myntos.domain.mva.registration` focused on orchestration and
workflow state while encapsulating two closely related migration diagnostics:

1. **Excluded revenue breakdown (``excluded_income_breakdown``):** Explains
   *why* posted revenue in the rolling 12-month window did not count toward the
   50 000 kr / 140 000 kr threshold (imported vouchers on ``3200``-``3999``,
   SAF-T code ``6`` exempt outside the VAT Act, or ordinary vouchers on
   ``3200``-``3999``). Never silently reclassifies entries; provides actionable
   ompostering guidance instead.
2. **External prior-turnover attestation:** Allows mid-year migrating
   businesses with only opening balances (no individual prior sales vouchers)
   to record self-attested prior-system taxable turnover for threshold tracking
   only. Automatically expires to ``0.00`` once ``as_of`` rolls older than the
   12-month window, and never enters statutory MVA-melding or Skattemelding
   calculations.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.models import Company
from myntos.domain.mva.errors import InvalidAdjustmentError

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_ONE = Decimal("1")
_MAX_EXTERNAL_PRIOR_TURNOVER = Decimal("999999999999.99")
DEFAULT_MAX_BREAKDOWN_SAMPLES = 5


class ExcludedIncomeReason(enum.StrEnum):
    """Why a rolling 12-month revenue bucket was excluded from taxable turnover."""

    IMPORTED_NON_TAXABLE_ACCOUNT = "imported_non_taxable_account"
    TAX_CODE_6 = "tax_code_6"
    NON_TAXABLE_ACCOUNT = "non_taxable_account"


@dataclass(frozen=True)
class RevenueLineRow:
    """Normalized posted revenue line (3000-3999) inside the rolling 12-month window."""

    transaction_id: int
    voucher_number: str
    posting_date: date
    account_number: str
    account_name: str
    journal_code: str
    credit: Decimal
    debit: Decimal
    tax_code: str | None
    standard_tax_code: str | None = None

    @property
    def effective_tax_code(self) -> str | None:
        return self.standard_tax_code or self.tax_code


@dataclass(frozen=True)
class ExcludedIncomeBucket:
    """Grouped diagnostic entry explaining excluded rolling 12-month revenue."""

    reason_code: ExcludedIncomeReason
    account_number: str
    account_name: str
    tax_code: str | None
    journal_code: str
    entry_count: int
    amount: Decimal
    voucher_ids: tuple[int, ...]
    voucher_numbers: tuple[str, ...]
    reclassify_hint: str


@dataclass(frozen=True)
class ExternalPriorTurnoverState:
    """Evaluated external prior-turnover state against a specific rolling 12m window."""

    amount: Decimal | None
    as_of: date | None
    note: str | None
    applied_amount: Decimal
    included: bool
    expired: bool
    disclaimer: str | None


@dataclass(frozen=True)
class TurnoverComputation:
    """Result of partitioning revenue lines, merging external turnover, and detecting crossing."""

    booked_taxable_turnover_12m: Decimal
    total_taxable_turnover_12m: Decimal
    excluded_income_12m: Decimal
    excluded_income_breakdown: tuple[ExcludedIncomeBucket, ...]
    crossed_on: date | None
    crossing_voucher_id: int | None


def format_kr(amount: Decimal, *, en: bool = False) -> str:
    """Format a whole-krone amount for Norwegian Bokmål or English prose."""
    whole = int(amount.quantize(_ONE, rounding=ROUND_HALF_UP))
    if en:
        return f"{whole:,} NOK"
    return f"{whole:,}".replace(",", " ") + " kr"


def is_threshold_taxable_line(
    account_number: str,
    tax_code: str | None,
    standard_tax_code: str | None = None,
) -> bool:
    """Whether a revenue line counts toward the statutory 50 000 / 140 000 kr threshold.

    Under merverdiavgiftsloven § 2-1 første ledd, taxable turnover (3000-3099)
    and zero-rated turnover within the VAT Act (3100-3199, including exports
    and ordinary pre-registration sales) count toward the threshold. Sales
    outside the VAT Act (kap. 3 unntatt, booked to 3200-3299 or coded with
    SAF-T code 6) and other non-turnover income (3300-3999) do not count.
    """
    return (
        ("3000" <= str(account_number) < "3200")
        and (tax_code != "6")
        and (standard_tax_code != "6")
    )


def classify_excluded_reason(
    *,
    account_number: str,
    tax_code: str | None,
    journal_code: str,
) -> ExcludedIncomeReason:
    """Classify why a non-qualifying revenue line was excluded from taxable turnover."""
    if journal_code == IMPORT_JOURNAL_ID and str(account_number) >= "3200":
        return ExcludedIncomeReason.IMPORTED_NON_TAXABLE_ACCOUNT
    if tax_code == "6":
        return ExcludedIncomeReason.TAX_CODE_6
    return ExcludedIncomeReason.NON_TAXABLE_ACCOUNT


def build_reclassify_hint(
    *,
    reason: ExcludedIncomeReason,
    account_number: str,
    tax_code: str | None,
    en: bool = False,
) -> str:
    """Build an actionable ompostering hint without ever reclassifying silently."""
    acc = str(account_number)
    is_other_income = acc >= "3300"

    if reason is ExcludedIncomeReason.IMPORTED_NON_TAXABLE_ACCOUNT:
        if tax_code == "6":
            if en:
                return (
                    f"Imported vouchers on account {acc} with VAT code 6 are treated as exempt "
                    "outside the VAT Act and excluded from the VAT threshold. If these were "
                    "actually taxable pre-registration sales, reclassify the amount with a "
                    f"manual voucher (debit {acc} / credit 3000 or 3100 without VAT code 6) "
                    "so the threshold tracker counts them."
                )
            return (
                f"Importerte bilag på konto {acc} med mva-kode 6 regnes som omsetning utenfor "
                "mva-loven og inngår ikke i mva-grensen. Hvis dette egentlig var avgiftspliktig "
                "omsetning før mva-registrering, bør beløpet omposteres med et manuelt bilag "
                f"(debet {acc} / kredit 3000 eller 3100 uten mva-kode 6) slik at mva-grensen "
                "teller det med."
            )
        if is_other_income:
            if en:
                return (
                    f"Imported vouchers on account {acc} are treated as other operating income "
                    "(3300-3999) outside the VAT threshold base. If the amount represents "
                    "taxable turnover, reclassify it with a manual voucher "
                    f"(debit {acc} / credit 3000 or 3100) so the threshold tracker counts it."
                )
            return (
                f"Importerte bilag på konto {acc} regnes som annen driftsinntekt (3300-3999) "
                "utenfor mva-grensen. Hvis beløpet gjelder avgiftspliktig omsetning, bør det "
                f"omposteres med et manuelt bilag (debet {acc} / kredit 3000 eller 3100) slik "
                "at mva-grensen teller det med."
            )
        if en:
            return (
                f"Imported vouchers on account {acc} are excluded from the VAT threshold because "
                "accounts 3200-3999 are treated as non-taxable income. If these imported sales "
                "were actually taxable turnover, reclassify them with a manual voucher "
                f"(debit {acc} / credit 3000 or 3100) so the threshold tracker counts them."
            )
        return (
            f"Importerte bilag på konto {acc} holdes utenfor mva-grensen fordi kontoer i "
            "3200-3999 regnes som ikke-avgiftspliktig inntekt. Hvis dette importerte salget "
            "egentlig var avgiftspliktig omsetning, bør det omposteres med et manuelt bilag "
            f"(debet {acc} / kredit 3000 eller 3100) slik at mva-grensen teller det med."
        )

    if reason is ExcludedIncomeReason.TAX_CODE_6:
        if en:
            return (
                f"Vouchers with VAT code 6 on account {acc} are marked as exempt outside the "
                "VAT Act and excluded from the VAT threshold. If these sales are actually "
                "taxable turnover, reclassify them with a manual voucher "
                f"(debit {acc} with VAT code 6 / credit 3000 or 3100 without VAT code 6)."
            )
        return (
            f"Bilag med mva-kode 6 på konto {acc} er ført som omsetning utenfor mva-loven og "
            "inngår ikke i mva-grensen. Hvis salget egentlig er avgiftspliktig omsetning, bør "
            f"beløpet omposteres med et manuelt bilag (debet {acc} med mva-kode 6 / kredit "
            "3000 eller 3100 uten mva-kode 6)."
        )

    if is_other_income:
        if en:
            return (
                f"Account {acc} is other operating income (3300-3999), which normally does not "
                "count as taxable turnover. If this amount is taxable sales, reclassify it with "
                f"a manual voucher (debit {acc} / credit 3000 or 3100)."
            )
        return (
            f"Konto {acc} er annen driftsinntekt (3300-3999) som normalt ikke regnes som "
            "avgiftspliktig omsetning. Hvis beløpet gjelder avgiftspliktig salg, bør det "
            f"omposteres med et manuelt bilag (debet {acc} / kredit 3000 eller 3100)."
        )
    if en:
        return (
            f"Account {acc} is exempt outside the VAT Act and excluded from the VAT threshold. "
            "If this income is actually taxable turnover, reclassify it with a manual voucher "
            f"(debit {acc} / credit 3000 or 3100)."
        )
    return (
        f"Konto {acc} er unntatt fra mva-loven og inngår ikke i mva-grensen. Hvis inntekten "
        "egentlig er avgiftspliktig omsetning, bør den omposteres med et manuelt bilag "
        f"(debet {acc} / kredit 3000 eller 3100)."
    )


@dataclass
class _BucketAccumulator:
    reason_code: ExcludedIncomeReason
    account_number: str
    account_name: str
    tax_code: str | None
    journal_code: str
    tx_nets: dict[int, tuple[str, Decimal]] = field(default_factory=dict)
    net_amount: Decimal = ZERO

    def add(self, *, transaction_id: int, voucher_number: str, net: Decimal) -> None:
        self.net_amount += net
        if transaction_id in self.tx_nets:
            prev_no, prev_net = self.tx_nets[transaction_id]
            self.tx_nets[transaction_id] = (prev_no, prev_net + net)
        else:
            self.tx_nets[transaction_id] = (voucher_number, net)


def build_excluded_income_breakdown(
    lines: Iterable[RevenueLineRow],
    *,
    en: bool = False,
    max_samples: int = DEFAULT_MAX_BREAKDOWN_SAMPLES,
) -> tuple[ExcludedIncomeBucket, ...]:
    """Group excluded revenue lines into actionable diagnostic buckets.

    Manual reclassifications (for example ``Dr 3200 / Cr 3100`` in journal
    ``MAN``/``DIV``) reduce matching positive buckets on the same account so
    reclassified imported balances disappear once corrected.
    """
    buckets: dict[tuple[ExcludedIncomeReason, str, str | None, str], _BucketAccumulator] = {}
    for row in lines:
        net = row.credit - row.debit
        if net == ZERO:
            continue
        effective_code = row.effective_tax_code
        reason = classify_excluded_reason(
            account_number=row.account_number,
            tax_code=effective_code,
            journal_code=row.journal_code,
        )
        key = (reason, row.account_number, effective_code, row.journal_code)
        acc = buckets.get(key)
        if acc is None:
            acc = _BucketAccumulator(
                reason_code=reason,
                account_number=row.account_number,
                account_name=row.account_name,
                tax_code=effective_code,
                journal_code=row.journal_code,
            )
            buckets[key] = acc
        acc.add(transaction_id=row.transaction_id, voucher_number=row.voucher_number, net=net)

    positive = [b for b in buckets.values() if b.net_amount > ZERO]
    negative = [b for b in buckets.values() if b.net_amount < ZERO]

    # Net cross-journal reclassifications (e.g. Dr 3200 in DIV against Cr 3200 in IMPORT)
    # against matching positive buckets, prioritizing IMPORT buckets first.
    positive.sort(
        key=lambda b: (
            0 if b.journal_code == IMPORT_JOURNAL_ID else 1,
            b.account_number,
            b.journal_code,
            b.reason_code.value,
        )
    )
    for neg in negative:
        deficit = -neg.net_amount
        for exact_tax in (True, False):
            if deficit <= ZERO:
                break
            for pos in positive:
                if deficit <= ZERO or pos.net_amount <= ZERO:
                    continue
                if pos.account_number != neg.account_number:
                    continue
                if exact_tax and pos.tax_code != neg.tax_code:
                    continue
                applied = min(pos.net_amount, deficit)
                pos.net_amount -= applied
                deficit -= applied

    results: list[ExcludedIncomeBucket] = []
    for b in positive:
        if b.net_amount <= ZERO:
            continue
        positive_vouchers = [
            (tx_id, vno) for tx_id, (vno, vnet) in b.tx_nets.items() if vnet > ZERO
        ]
        sample = positive_vouchers[:max_samples]
        results.append(
            ExcludedIncomeBucket(
                reason_code=b.reason_code,
                account_number=b.account_number,
                account_name=b.account_name,
                tax_code=b.tax_code,
                journal_code=b.journal_code,
                entry_count=len(positive_vouchers),
                amount=b.net_amount.quantize(_ORE, rounding=ROUND_HALF_UP),
                voucher_ids=tuple(tx_id for tx_id, _ in sample),
                voucher_numbers=tuple(vno for _, vno in sample),
                reclassify_hint=build_reclassify_hint(
                    reason=b.reason_code,
                    account_number=b.account_number,
                    tax_code=b.tax_code,
                    en=en,
                ),
            )
        )

    results.sort(
        key=lambda item: (
            -item.amount,
            item.account_number,
            item.journal_code,
            item.reason_code.value,
        )
    )
    return tuple(results)


def evaluate_external_prior_turnover(
    company: Company,
    *,
    window_start: date,
    window_end: date,
    threshold_amount: Decimal,
    en: bool = False,
) -> ExternalPriorTurnoverState:
    """Evaluate self-attested prior-system turnover against ``[window_start, window_end]``."""
    raw_amount = getattr(company, "external_prior_turnover_amount", None)
    ext_as_of = getattr(company, "external_prior_turnover_as_of", None)
    ext_note = getattr(company, "external_prior_turnover_note", None)

    if raw_amount is None or ext_as_of is None:
        return ExternalPriorTurnoverState(
            amount=None,
            as_of=None,
            note=None,
            applied_amount=ZERO,
            included=False,
            expired=False,
            disclaimer=None,
        )

    amount = Decimal(raw_amount).quantize(_ORE, rounding=ROUND_HALF_UP)
    if amount <= ZERO:
        return ExternalPriorTurnoverState(
            amount=None,
            as_of=None,
            note=None,
            applied_amount=ZERO,
            included=False,
            expired=False,
            disclaimer=None,
        )

    limit_str = format_kr(threshold_amount, en=en)
    if ext_as_of < window_start:
        disclaimer = (
            (
                f"Recorded external prior turnover as of {ext_as_of.isoformat()} falls outside "
                f"the rolling 12-month window ({window_start.isoformat()} to "
                f"{window_end.isoformat()}) and contributes 0.00 NOK toward the VAT threshold. "
                "It is never included in the MVA-melding or Skattemelding."
            )
            if en
            else (
                f"Registrert ekstern omsetning per {ext_as_of.strftime('%d.%m.%Y')} ligger "
                f"utenfor 12-månedersvinduet ({window_start.strftime('%d.%m.%Y')} til "
                f"{window_end.strftime('%d.%m.%Y')}) og teller derfor 0,00 kr mot mva-grensen. "
                "Beløpet inngår aldri i MVA-meldingen eller Skattemeldingen."
            )
        )
        return ExternalPriorTurnoverState(
            amount=amount,
            as_of=ext_as_of,
            note=ext_note,
            applied_amount=ZERO,
            included=False,
            expired=True,
            disclaimer=disclaimer,
        )

    if ext_as_of > window_end:
        disclaimer = (
            (
                f"Recorded external prior turnover as of {ext_as_of.isoformat()} is after the "
                f"selected reference date ({window_end.isoformat()}) and contributes 0.00 NOK "
                "in this window. It is never included in the MVA-melding or Skattemelding."
            )
            if en
            else (
                f"Registrert ekstern omsetning per {ext_as_of.strftime('%d.%m.%Y')} ligger etter "
                f"valgt oppslagsdato ({window_end.strftime('%d.%m.%Y')}) og teller derfor "
                "0,00 kr i dette vinduet. Beløpet inngår aldri i MVA-meldingen eller "
                "Skattemeldingen."
            )
        )
        return ExternalPriorTurnoverState(
            amount=amount,
            as_of=ext_as_of,
            note=ext_note,
            applied_amount=ZERO,
            included=False,
            expired=False,
            disclaimer=disclaimer,
        )

    disclaimer = (
        (
            "Self-attested turnover from a previous accounting system is used only to track "
            f"the {limit_str} VAT registration threshold (Merverdiavgiftsloven § 2-1). "
            "This amount is never included in the MVA-melding, financial reports, or "
            "Skattemelding."
        )
        if en
        else (
            "Egenerklært omsetning fra tidligere regnskapsprogram brukes kun til å følge "
            f"mva-grensen på {limit_str} (merverdiavgiftsloven § 2-1). Beløpet inngår aldri "
            "i MVA-meldingen, regnskapsrapportene eller Skattemeldingen."
        )
    )
    return ExternalPriorTurnoverState(
        amount=amount,
        as_of=ext_as_of,
        note=ext_note,
        applied_amount=amount,
        included=True,
        expired=False,
        disclaimer=disclaimer,
    )


def compute_turnover_and_crossing(
    rows: Iterable[RevenueLineRow],
    *,
    threshold: Decimal,
    external_state: ExternalPriorTurnoverState,
    en: bool = False,
) -> TurnoverComputation:
    """Partition 12-month revenue lines, build excluded diagnostics, and find crossing."""
    taxable_by_tx: dict[int, tuple[date, Decimal]] = {}
    excluded_rows: list[RevenueLineRow] = []
    excluded_total = ZERO

    for row in rows:
        net = row.credit - row.debit
        if net == ZERO:
            continue
        if is_threshold_taxable_line(
            row.account_number,
            row.tax_code,
            row.standard_tax_code,
        ):
            tx_id = row.transaction_id
            if tx_id in taxable_by_tx:
                prev_date, prev_amt = taxable_by_tx[tx_id]
                taxable_by_tx[tx_id] = (prev_date, prev_amt + net)
            else:
                taxable_by_tx[tx_id] = (row.posting_date, net)
        else:
            excluded_total += net
            excluded_rows.append(row)

    booked_raw = sum((amt for _, amt in taxable_by_tx.values()), start=ZERO)
    booked_turnover = max(ZERO, booked_raw).quantize(_ORE, rounding=ROUND_HALF_UP)
    total_turnover = max(ZERO, booked_raw + external_state.applied_amount).quantize(
        _ORE, rounding=ROUND_HALF_UP
    )
    excluded_income = max(ZERO, excluded_total).quantize(_ORE, rounding=ROUND_HALF_UP)

    # Merge active external prior turnover chronologically with posted taxable
    # vouchers (external attestation ordered before vouchers on the same day).
    events: list[tuple[date, int, int | None, Decimal]] = []
    if external_state.included and external_state.as_of is not None:
        events.append((external_state.as_of, 0, None, external_state.applied_amount))
    for tx_id, (posting_date, net_amt) in taxable_by_tx.items():
        events.append((posting_date, 1, tx_id, net_amt))
    events.sort(key=lambda item: (item[0], item[1], item[2] or 0))

    running = ZERO
    crossed_on: date | None = None
    crossing_voucher_id: int | None = None
    for event_date, _kind, event_tx_id, amt in events:
        running += amt
        if running <= threshold:
            # A credit note / reversal pulling cumulative turnover back at or
            # below the threshold cancels the earlier crossing so a later sale
            # identifies the true crossing date and voucher.
            crossed_on = None
            crossing_voucher_id = None
        elif crossed_on is None:
            crossed_on = event_date
            crossing_voucher_id = event_tx_id
    if total_turnover <= threshold:
        crossed_on = None
        crossing_voucher_id = None

    breakdown = (
        build_excluded_income_breakdown(excluded_rows, en=en) if excluded_income > ZERO else ()
    )

    return TurnoverComputation(
        booked_taxable_turnover_12m=booked_turnover,
        total_taxable_turnover_12m=total_turnover,
        excluded_income_12m=excluded_income,
        excluded_income_breakdown=breakdown,
        crossed_on=crossed_on,
        crossing_voucher_id=crossing_voucher_id,
    )


@dataclass(frozen=True)
class ChecklistStep:
    """One guided step in the MVA registration transition."""

    key: str
    title: str
    detail: str
    done: bool
    action_needed: bool


def build_registration_checklist(
    *,
    threshold_amount: Decimal,
    threshold_reached: bool,
    is_registered: bool,
    crossed_on: date | None,
    remaining_amount: Decimal,
    vat_registered_from: date | None,
    pending_etter_count: int,
    completed_etter_count: int,
    total_claimed_vat: Decimal,
    retro_candidate_count: int,
    estimated_recoverable_vat: Decimal,
    en: bool = False,
) -> tuple[ChecklistStep, ...]:
    """Build the four-step guided checklist for the MVA registration transition."""
    limit_str = format_kr(threshold_amount, en=en)
    has_pending_etter = pending_etter_count > 0
    etter_done = is_registered and not has_pending_etter
    retro_done = is_registered and (total_claimed_vat > ZERO or retro_candidate_count == 0)

    return (
        ChecklistStep(
            key="threshold",
            title=(
                f"Reach {limit_str} in 12 months" if en else f"Passer {limit_str} på 12 måneder"
            ),
            detail=(
                (
                    f"Crossed on {crossed_on.isoformat()}."
                    if crossed_on
                    else "Threshold reached or already VAT-registered."
                )
                if threshold_reached
                else f"{format_kr(remaining_amount, en=True)} remaining."
            )
            if en
            else (
                (
                    f"Passert {crossed_on.strftime('%d.%m.%Y')}."
                    if crossed_on
                    else "Grensen er nådd eller selskapet er allerede mva-registrert."
                )
                if threshold_reached
                else f"{format_kr(remaining_amount)} gjenstår."
            ),
            done=threshold_reached,
            action_needed=False,
        ),
        ChecklistStep(
            key="register",
            title=(
                "Register in Merverdiavgiftsregisteret"
                if en
                else "Registrer i Merverdiavgiftsregisteret"
            ),
            detail=(
                (
                    f"Registered from {vat_registered_from.isoformat()}."
                    if vat_registered_from
                    else "Active in Myntos."
                )
                if is_registered
                else (
                    "Submit registration at Skatteetaten and activate it here once approved."
                    if threshold_reached
                    else "Apply once taxable turnover passes the threshold."
                )
            )
            if en
            else (
                (
                    f"Registrert fra {vat_registered_from.strftime('%d.%m.%Y')}."
                    if vat_registered_from
                    else "Aktivert i Myntos."
                )
                if is_registered
                else (
                    (
                        "Send søknad hos Skatteetaten og aktiver mva-registrering her når den "
                        "er godkjent."
                    )
                    if threshold_reached
                    else "Søk når avgiftspliktig omsetning passerer grensen."
                )
            ),
            done=is_registered,
            action_needed=threshold_reached and not is_registered,
        ),
        ChecklistStep(
            key="etterfakturering",
            title=(
                "Invoice VAT retroactively (etterfakturering)"
                if en
                else "Etterfakturer mva på kryssingsfakturaer"
            ),
            detail=(
                (
                    (
                        f"{pending_etter_count} invoice(s) without VAT ready for supplemental VAT "
                        "invoicing."
                    )
                    if has_pending_etter
                    else (
                        f"{completed_etter_count} invoice(s) updated with VAT."
                        if completed_etter_count
                        else "No 0 % invoices waiting for VAT."
                    )
                )
                if en
                else (
                    f"{pending_etter_count} faktura(er) uten mva klare for etterfakturering."
                    if has_pending_etter
                    else (
                        f"{completed_etter_count} faktura(er) er etterfakturert med mva."
                        if completed_etter_count
                        else "Ingen 0 %-fakturaer som venter på etterfakturering."
                    )
                )
            ),
            done=etter_done,
            action_needed=is_registered and has_pending_etter,
        ),
        ChecklistStep(
            key="tilbakegaaende",
            title=(
                "Claim retroactive input VAT (§ 8-6)"
                if en
                else "Tilbakegående avgiftsoppgjør (§ 8-6)"
            ),
            detail=(
                (
                    (f"Claimed {format_kr(total_claimed_vat, en=True)} in pre-registration VAT.")
                    if total_claimed_vat > ZERO
                    else (
                        f"{retro_candidate_count} pre-registration purchase(s) found "
                        f"(est. {format_kr(estimated_recoverable_vat, en=True)})."
                        if retro_candidate_count
                        else "No eligible pre-registration purchases found."
                    )
                )
                if en
                else (
                    (f"Krevd {format_kr(total_claimed_vat)} i inngående mva før registrering.")
                    if total_claimed_vat > ZERO
                    else (
                        f"{retro_candidate_count} kjøp før registrering funnet "
                        f"(anslått {format_kr(estimated_recoverable_vat)})."
                        if retro_candidate_count
                        else "Ingen aktuelle kjøp funnet før registreringsdatoen."
                    )
                )
            ),
            done=retro_done,
            action_needed=is_registered and total_claimed_vat == ZERO and retro_candidate_count > 0,
        ),
    )


async def update_external_prior_turnover(
    db: AsyncSession,
    *,
    company: Company,
    amount: Decimal | None,
    as_of: date | None,
    note: str | None = None,
    today: date | None = None,
) -> Company:
    """Validate and persist self-attested prior-system taxable turnover for threshold tracking."""
    if company.orgnr is None:
        raise InvalidAdjustmentError(
            "privatperson uten organisasjonsnummer kan ikke registreres i Merverdiavgiftsregisteret"
        )

    if amount is None:
        company.external_prior_turnover_amount = None
        company.external_prior_turnover_as_of = None
        company.external_prior_turnover_note = None
        await db.flush()
        return company

    if not amount.is_finite():
        raise InvalidAdjustmentError("ekstern omsetning må være et gyldig beløp")
    if amount < ZERO:
        raise InvalidAdjustmentError("ekstern omsetning kan ikke være negativ")
    if amount > _MAX_EXTERNAL_PRIOR_TURNOVER:
        raise InvalidAdjustmentError("ekstern omsetning overstiger maksimalt tillatt beløp")
    try:
        quantized = amount.quantize(_ORE)
    except InvalidOperation as exc:
        raise InvalidAdjustmentError("ekstern omsetning kan ha høyst to desimaler") from exc
    if amount != quantized:
        raise InvalidAdjustmentError("ekstern omsetning kan ha høyst to desimaler")

    if amount == ZERO:
        company.external_prior_turnover_amount = None
        company.external_prior_turnover_as_of = None
        company.external_prior_turnover_note = None
        await db.flush()
        return company

    if as_of is None:
        raise InvalidAdjustmentError("oppgi dato (per dato) for ekstern omsetning")
    ref_today = today or oslo_today()
    if as_of > ref_today:
        raise InvalidAdjustmentError("dato for ekstern omsetning kan ikke være frem i tid")
    if as_of.year < 2000:
        raise InvalidAdjustmentError("ugyldig dato for ekstern omsetning")

    cleaned_note: str | None = None
    if note is not None:
        stripped = note.strip()
        if len(stripped) > 255:
            raise InvalidAdjustmentError("merknad for ekstern omsetning kan være høyst 255 tegn")
        cleaned_note = stripped or None

    company.external_prior_turnover_amount = amount.quantize(_ORE)
    company.external_prior_turnover_as_of = as_of
    company.external_prior_turnover_note = cleaned_note
    await db.flush()
    return company
