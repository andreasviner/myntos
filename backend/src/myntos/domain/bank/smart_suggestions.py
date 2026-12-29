"""Built-in deterministic recognition and grouped booking for routine bank fees and interest.

Norwegian business accounts accumulate small recurring card/transaction fees
(for example SpareBank 1 SMN ``VAREKJØP M/VISA 2 TRANS(ER) TYPE 714``,
``VAREKJØP 1 TRANS(ER) TYPE 709``, DNB/Nordea/Folio ``kontohold`` and
``gebyr`` lines) as well as bank interest lines. Under Norwegian bookkeeping
practice, bank fees and bank interest do not require a separate invoice or
receipt (the bank statement itself is primary documentation), yet they still
must be booked to ``7770`` / ``8050`` / ``8150`` (VAT code ``0``) so the GL
bank balance reconciles to the real bank statement.

- **Zero setup:** surfaces automatically on unmatched lines that do not already
  have a stronger voucher, invoice, Mottatt, internal transfer, or custom bank
  rule match. User-configured :class:`BankRule` rows always outrank built-in
  suggestions.
- **Never auto-posted on import:** every posting requires explicit confirmation.
- **Grouped same-day vouchers:** when ``group_same_day=True`` (default),
  multiple routine fees on the same bank account and booking date (e.g.
  ``-8``, ``-4``, and ``-12 kr`` on Oct 31) post as **one** combined ``-24 kr``
  voucher linked to all lines via :class:`BankVoucherSplitLine`
  (``match_kind="splittet_bilag"``), keeping the ledger clean and easy to undo.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.i18n import is_english
from myntos.domain.bank import matching
from myntos.domain.bank.errors import BankLineAlreadyMatchedError, BankMatchMismatchError
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import BankVoucherSplitLine
from myntos.domain.bank.rules import RuleSuggestion
from myntos.domain.bank.service._common import (
    _ORE,
    MATCH_CREATED,
    MATCH_SPLIT_VOUCHER,
    InvoiceHint,
    get_line,
    is_line_matched_clause,
)
from myntos.domain.bank.service.booking import _payment_account_for_line
from myntos.domain.bank.service.reconciliation import _link
from myntos.domain.bank.service.suggestions import facts
from myntos.domain.bank.transfers import InternalTransferSuggestion
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger import period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowDirection
from myntos.domain.ledger.chart import NO_VAT_CODE
from myntos.domain.ledger.errors import ClosedFinancialYearError
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod

SmartKind = Literal["bankgebyr", "renteinntekt", "rentekostnad"]

MAX_BATCH_SMART_LINES = 100
_MAX_BUILT_IN_FEE_AMOUNT = Decimal("5000.00")
_MAX_BANK_COUNTERPARTY_SOFT_FEE = Decimal("1500.00")

# SpareBank 1 / Nets / Eika monthly card and payment transaction fee bundles,
# e.g. "VAREKJØP M/VISA 2 TRANS(ER) TYPE 714" or "VAREKJØP 1 TRANS(ER) TYPE 709".
_TRANS_TYPE_FEE_RE = re.compile(
    r"\btrans(?:\(er\)|er|\.)\s+type\s*\d{2,4}\b"
    r"|\b(?:varekj[øo]p|nettgiro|avtalegiro|efaktura|overf[øo]ring|betaling|utland)\b"
    r".{0,40}\btrans(?:\(er\)|er|\.)\b",
    re.IGNORECASE,
)

# Explicit Norwegian bank/card fee terms that reliably identify 7770 fees.
_EXPLICIT_FEE_PHRASES: tuple[str, ...] = (
    "bankgebyr",
    "kortgebyr",
    "årsgebyr",
    "arsgebyr",
    "termingebyr",
    "transaksjonsgebyr",
    "kontohold",
    "kontoavgift",
    "kortavgift",
    "årsavgift kort",
    "nettbankgebyr",
    "nettbankpris",
    "bedriftspakke",
    "prisliste",
    "valutapåslag",
    "valutapaslag",
    "utlandsgebyr",
    "betalingsgebyr",
    "remitteringsgebyr",
    "ocr-gebyr",
    "ocr gebyr",
    "kid-gebyr",
    "kid gebyr",
    "etableringsgebyr",
    "omkostninger bank",
    "gebyr bank",
)

# Terms that look fee-like in prose but belong to non-bank costs or settlements.
_NON_BANK_FEE_EXCLUSIONS: tuple[str, ...] = (
    "purregebyr",
    "inkasso",
    "fakturagebyr",
    "tinglysing",
    "bompenger",
    "bomring",
    "parkering",
    "tollvesen",
    "tolletaten",
    "skatteetaten",
    "brønnøysund",
    "bronnoysund",
    "altinn",
    "vegvesen",
    "kredittkort",
    "faktura",
    "avdrag",
    "nedbetaling",
    "terminbeløp",
    "terminbelop",
    "lån",
    "laan",
    "vipps",
    "stripe",
    "klarna",
    "paypal",
    "izettle",
    "zettle",
    "sumup",
)

_NORWEGIAN_BANK_TOKENS: tuple[str, ...] = (
    "sparebank",
    "dnb",
    "nordea",
    "handelsbanken",
    "danske bank",
    "sbanken",
    "bulder",
    "eika",
    "storebrand bank",
    "klp banken",
    "landkreditt",
    "cultura bank",
    "spareskillingsbanken",
    "rogabank",
    "nordmøre sparebank",
    "romsdal sparebank",
)

_BANK_SOFT_FEE_TOKENS: tuple[str, ...] = (
    "gebyr",
    "pris",
    "avgift",
    "omkostning",
    "kontohold",
    "pakke",
    "nettbank",
    "trans(er)",
    "type 7",
    "bankaxept",
    "kort",
)

_INTEREST_IN_EXPLICIT: tuple[str, ...] = (
    "kreditrente",
    "kreditrenter",
    "renteinntekt",
    "renteinntekter",
    "kapitalisering",
)
_INTEREST_OUT_EXPLICIT: tuple[str, ...] = (
    "debetrente",
    "debetrenter",
    "rentekostnad",
    "rentekostnader",
    "overtrekksrente",
    "kredittrente",
)
_INTEREST_EXCLUSIONS: tuple[str, ...] = (
    "forsinkelsesrente",
    "morarente",
    "faktura",
    "avdrag",
    "nedbetaling",
    "terminbeløp",
    "terminbelop",
    "purring",
    "inkasso",
)


@dataclass(frozen=True)
class SmartSuggestion:
    """Built-in deterministic suggestion for a bank fee or bank interest line."""

    kind: SmartKind
    type_code: str
    type_label: str
    tax_code: str
    description: str
    reason: str
    no_receipt_required: bool = True


@dataclass(frozen=True)
class SmartBookingResult:
    """Summary of atomically booked built-in fee/interest lines."""

    vouchers_created: int
    lines_reconciled: int
    lines: tuple[BankStatementLine, ...]
    vouchers: tuple[Transaction, ...]


def _direct_bank_tokens() -> tuple[str, ...]:
    """The banks that can be connected directly, so a new one is recognised here at once."""
    # Imported here because the connector package imports this one for its bank sync.
    from myntos.domain.koblinger.adapters import connector_names
    from myntos.domain.koblinger.canonical import ConnectorCategory

    return tuple(name.casefold() for name in connector_names(ConnectorCategory.BANK))


def _is_norwegian_bank(counterparty: str | None) -> bool:
    if not counterparty:
        return False
    lowered = counterparty.strip().casefold()
    return any(token in lowered for token in (*_NORWEGIAN_BANK_TOKENS, *_direct_bank_tokens()))


def _clean_bank_label(counterparty: str | None) -> str | None:
    if not counterparty:
        return None
    cleaned = " ".join(counterparty.strip().split())
    return cleaned[:80] if cleaned else None


def detect_smart_suggestion(line: matching.LineFacts) -> SmartSuggestion | None:
    """Return a built-in bank fee or bank interest suggestion, or ``None``."""
    en = is_english()
    counterparty = (line.counterparty_name or "").strip()
    remittance = (line.remittance or "").strip()
    additional = (line.additional_info or "").strip()
    haystack = " ".join(part for part in (counterparty, remittance, additional) if part)
    if not haystack:
        return None
    lower = haystack.casefold()
    bank_cp = _is_norwegian_bank(counterparty)
    bank_label = _clean_bank_label(counterparty) if bank_cp else None

    # --- Bank interest income (INN -> 8050) ---
    if line.direction is CashFlowDirection.INN:
        if not any(ex in lower for ex in _INTEREST_EXCLUSIONS):
            explicit_in = any(term in lower for term in _INTEREST_IN_EXPLICIT)
            soft_in = bank_cp and ("rente" in lower)
            if explicit_in or soft_in:
                entry = CASH_FLOW_TYPES["renteinntekt"]
                desc = (
                    (f"Interest income ({bank_label})" if en else f"Renteinntekt ({bank_label})")
                    if bank_label
                    else ("Interest income" if en else "Renteinntekt")
                )
                return SmartSuggestion(
                    kind="renteinntekt",
                    type_code=entry.code,
                    type_label=entry.label,
                    tax_code=NO_VAT_CODE,
                    description=desc[:255],
                    reason=(
                        "Bank interest income (no separate receipt required)"
                        if en
                        else "Renteinntekt fra banken (krever ikke eget vedlegg)"
                    ),
                    no_receipt_required=True,
                )
        return None

    # --- Outgoing lines (UT): bank interest expense (8150) or bank/card fees (7770) ---
    if not any(ex in lower for ex in _INTEREST_EXCLUSIONS):
        explicit_out = any(term in lower for term in _INTEREST_OUT_EXPLICIT)
        soft_out = bank_cp and ("rente" in lower) and ("gebyr" not in lower)
        if explicit_out or soft_out:
            entry = CASH_FLOW_TYPES["rentekostnad"]
            desc = (
                (f"Bank interest ({bank_label})" if en else f"Rentekostnad ({bank_label})")
                if bank_label
                else ("Bank interest" if en else "Rentekostnad")
            )
            return SmartSuggestion(
                kind="rentekostnad",
                type_code=entry.code,
                type_label=entry.label,
                tax_code=NO_VAT_CODE,
                description=desc[:255],
                reason=(
                    "Bank interest expense (no separate receipt required)"
                    if en
                    else "Rentekostnad fra banken (krever ikke eget vedlegg)"
                ),
                no_receipt_required=True,
            )

    if line.amount > _MAX_BUILT_IN_FEE_AMOUNT:
        return None
    if any(ex in lower for ex in _NON_BANK_FEE_EXCLUSIONS):
        return None

    is_trans_bundle = _TRANS_TYPE_FEE_RE.search(haystack) is not None
    is_explicit_fee = any(phrase in lower for phrase in _EXPLICIT_FEE_PHRASES)
    is_standalone_gebyr = re.search(r"\bgebyr(?:er)?\b", lower) is not None and (
        bank_cp or line.amount <= Decimal("500.00")
    )
    is_bank_soft_fee = (
        bank_cp
        and line.amount <= _MAX_BANK_COUNTERPARTY_SOFT_FEE
        and any(tok in lower for tok in _BANK_SOFT_FEE_TOKENS)
    )

    if not (is_trans_bundle or is_explicit_fee or is_standalone_gebyr or is_bank_soft_fee):
        return None

    entry = CASH_FLOW_TYPES["bankgebyr"]
    if is_trans_bundle:
        base_desc = "Card and transaction fees" if en else "Kort- og transaksjonsgebyr"
        reason = (
            "Bank card/transaction fee (no separate receipt required)"
            if en
            else "Kort- og transaksjonsgebyr fra banken (krever ikke eget vedlegg)"
        )
    else:
        base_desc = "Bank and card fees" if en else "Bank- og kortgebyr"
        reason = (
            "Bank fee (no separate receipt required)"
            if en
            else "Bankgebyr fra banken (krever ikke eget vedlegg)"
        )
    desc = f"{base_desc} ({bank_label})" if bank_label else base_desc
    return SmartSuggestion(
        kind="bankgebyr",
        type_code=entry.code,
        type_label=entry.label,
        tax_code=NO_VAT_CODE,
        description=desc[:255],
        reason=reason,
        no_receipt_required=True,
    )


def _has_higher_priority_match(
    line: BankStatementLine,
    *,
    voucher_suggestions: Mapping[int, Sequence[matching.Suggestion]],
    invoices: Mapping[str, InvoiceHint],
    supplier_suggestions: Mapping[int, Sequence[matching.SupplierInvoiceSuggestion]],
    ehf_suggestions: Mapping[int, Sequence[matching.IncomingEhfSuggestion]] | None,
    mail_suggestions: Mapping[int, Sequence[matching.IncomingMailSuggestion]] | None,
    transfer_suggestions: Mapping[int, InternalTransferSuggestion] | None,
    rule_suggestions: Mapping[int, RuleSuggestion] | None,
    subledger_line_ids: set[int] | frozenset[int] | None = None,
) -> bool:
    if subledger_line_ids and line.id in subledger_line_ids:
        return True
    if voucher_suggestions.get(line.id):
        return True
    if supplier_suggestions.get(line.id):
        return True
    if ehf_suggestions and ehf_suggestions.get(line.id):
        return True
    if mail_suggestions and any(s.strong for s in mail_suggestions.get(line.id, ())):
        return True
    if transfer_suggestions and line.id in transfer_suggestions:
        return True
    if rule_suggestions and line.id in rule_suggestions:
        return True
    if line.direction is CashFlowDirection.INN and line.kid:
        hint = invoices.get(line.kid)
        if hint is not None and hint.state in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            return True
    return False


def suggest_smart_lines(
    lines: Sequence[BankStatementLine],
    *,
    voucher_suggestions: Mapping[int, Sequence[matching.Suggestion]],
    invoices: Mapping[str, InvoiceHint],
    supplier_suggestions: Mapping[int, Sequence[matching.SupplierInvoiceSuggestion]],
    ehf_suggestions: Mapping[int, Sequence[matching.IncomingEhfSuggestion]] | None = None,
    mail_suggestions: Mapping[int, Sequence[matching.IncomingMailSuggestion]] | None = None,
    transfer_suggestions: Mapping[int, InternalTransferSuggestion] | None = None,
    rule_suggestions: Mapping[int, RuleSuggestion] | None = None,
    subledger_line_ids: set[int] | frozenset[int] | None = None,
) -> dict[int, SmartSuggestion]:
    """Attach built-in bank fee / interest suggestions to eligible unmatched lines."""
    found: dict[int, SmartSuggestion] = {}
    for line in lines:
        if line.is_matched:
            continue
        if _has_higher_priority_match(
            line,
            voucher_suggestions=voucher_suggestions,
            invoices=invoices,
            supplier_suggestions=supplier_suggestions,
            ehf_suggestions=ehf_suggestions,
            mail_suggestions=mail_suggestions,
            transfer_suggestions=transfer_suggestions,
            rule_suggestions=rule_suggestions,
            subledger_line_ids=subledger_line_ids,
        ):
            continue
        suggestion = detect_smart_suggestion(facts(line))
        if suggestion is not None:
            found[line.id] = suggestion
    return found


def _grouped_description(suggestion: SmartSuggestion, bucket: Sequence[BankStatementLine]) -> str:
    if len(bucket) == 1:
        return suggestion.description
    en = is_english()
    bank_label = next(
        (
            _clean_bank_label(ln.counterparty_name)
            for ln in bucket
            if _is_norwegian_bank(ln.counterparty_name)
        ),
        None,
    )
    if suggestion.kind == "bankgebyr":
        base = "Bank and card fees" if en else "Bank- og kortgebyr"
    elif suggestion.kind == "renteinntekt":
        base = "Interest income" if en else "Renteinntekt"
    else:
        base = "Bank interest" if en else "Rentekostnad"
    count_label = f"{len(bucket)} lines" if en else f"{len(bucket)} linjer"
    suffix = f"{count_label}, {bank_label}" if bank_label else count_label
    return f"{base} ({suffix})"[:255]


async def book_smart_lines(
    db: AsyncSession,
    *,
    company: Company,
    line_pks: Sequence[int],
    group_same_day: bool = True,
    created_by_user_id: int | None = None,
) -> SmartBookingResult:
    """Atomically book confirmed built-in fee/interest lines, grouping same-day lines when asked.

    When ``group_same_day`` is true, lines sharing the same
    ``(bank_account_id, booking_date, type_code, tax_code, direction)`` post as
    a single combined voucher linked to all lines via
    :class:`BankVoucherSplitLine` (``match_kind="splittet_bilag"``). Singletons
    (or all lines when ``group_same_day=False``) link 1:1 as ``opprettet``.
    """
    if not line_pks:
        raise BankMatchMismatchError("velg minst en banklinje som skal bokføres")
    if len(line_pks) > MAX_BATCH_SMART_LINES:
        raise BankMatchMismatchError(
            f"du kan bokføre høyst {MAX_BATCH_SMART_LINES} banklinjer per forsendelse"
        )
    unique_pks = list(dict.fromkeys(line_pks))
    if len(unique_pks) != len(line_pks):
        raise BankMatchMismatchError("samme banklinje kan ikke være med to ganger i samme liste")

    # Lock in ascending primary-key order to prevent concurrent deadlocks, and
    # resolve every id inside ``company`` first so foreign IDs always 404.
    locked_by_id: dict[int, BankStatementLine] = {}
    for pk in sorted(unique_pks):
        locked_by_id[pk] = await get_line(db, company=company, line_pk=pk, for_update=True)
    ordered_lines = [locked_by_id[pk] for pk in unique_pks]

    detected: dict[int, SmartSuggestion] = {}
    for line in ordered_lines:
        if line.is_matched:
            raise BankLineAlreadyMatchedError("en av banklinjene er allerede avstemt")
        suggestion = detect_smart_suggestion(facts(line))
        if suggestion is None:
            raise BankMatchMismatchError(
                "en av banklinjene ble ikke gjenkjent som bankgebyr eller rente. "
                "Før den som vanlig bilag i stedet"
            )
        await period_locks.require_period_open(db, company=company, on=line.booking_date)
        detected[line.id] = suggestion

    # Canonical lock order: pre-lock all distinct FinancialYear rows in ascending
    # year order BEFORE record_cash_flow acquires Journal(KASSE) FOR UPDATE.
    min_date_by_year: dict[int, date] = {}
    for line in ordered_lines:
        prev_day = min_date_by_year.get(line.booking_date.year)
        if prev_day is None or line.booking_date < prev_day:
            min_date_by_year[line.booking_date.year] = line.booking_date
    for fy_year in sorted(min_date_by_year):
        try:
            await ledger_service.ensure_financial_year(
                db, company, fy_year, on=min_date_by_year[fy_year]
            )
        except ClosedFinancialYearError as error:
            raise ClosedFinancialYearError(
                f"regnskapsåret {fy_year} er avsluttet. "
                "Gjenåpne året under Årsavslutning før banklinjene kan bokføres"
            ) from error

    buckets: list[tuple[SmartSuggestion, list[BankStatementLine]]] = []
    if group_same_day:
        bucket_index: dict[tuple[int, date, str, str, str], int] = {}
        for line in ordered_lines:
            sugg = detected[line.id]
            key = (
                line.bank_account_id,
                line.booking_date,
                sugg.type_code,
                sugg.tax_code,
                line.direction.value,
            )
            idx = bucket_index.get(key)
            if idx is None:
                bucket_index[key] = len(buckets)
                buckets.append((sugg, [line]))
            else:
                buckets[idx][1].append(line)
    else:
        for line in ordered_lines:
            buckets.append((detected[line.id], [line]))

    now = utc_now()
    vouchers: list[Transaction] = []
    for sugg, bucket in buckets:
        anchor = bucket[0]
        payment_account_number = await _payment_account_for_line(db, anchor)
        total_amount = sum((ln.amount for ln in bucket), ZERO).quantize(_ORE)
        description = _grouped_description(sugg, bucket)
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=sugg.type_code,
            occurred_on=anchor.booking_date,
            gross_amount=total_amount,
            description=description,
            tax_code=sugg.tax_code,
            payment_method=PaymentMethod.BANK,
            payment_account_number=payment_account_number,
            created_by_user_id=created_by_user_id,
        )
        vouchers.append(tx)
        if len(bucket) == 1:
            await _link(db, anchor, tx, kind=MATCH_CREATED, user_id=created_by_user_id)
        else:
            for ln in bucket:
                db.add(
                    BankVoucherSplitLine(
                        company_id=company.id,
                        transaction_pk=tx.id,
                        bank_line_id=ln.id,
                        allocated_amount=ln.amount.quantize(_ORE),
                        matched_at=now,
                        matched_by_user_id=created_by_user_id,
                    )
                )
                ln.match_kind = MATCH_SPLIT_VOUCHER
                ln.matched_at = now
                ln.matched_by_user_id = created_by_user_id
            try:
                await db.flush()
            except IntegrityError as error:
                raise BankLineAlreadyMatchedError(
                    "en av banklinjene ble avstemt samtidig. Prøv igjen"
                ) from error

    return SmartBookingResult(
        vouchers_created=len(vouchers),
        lines_reconciled=len(ordered_lines),
        lines=tuple(ordered_lines),
        vouchers=tuple(vouchers),
    )


# --- Same-account card refund pairing hints --------------------------------------

RefundRole = Literal["refusjon", "opprinnelig_kjop"]

_REFUND_WINDOW_DAYS = 45
_REFUND_NOISE = frozenset(
    {
        "kurs",
        "nok",
        "eur",
        "usd",
        "gbp",
        "sek",
        "dkk",
        "visa",
        "mastercard",
        "debit",
        "credit",
        "bank",
        "store",
        "shop",
        "pay",
        "payment",
        "global",
        "online",
        "trans",
        "type",
    }
)


@dataclass(frozen=True)
class RefundPairHint:
    """Advisory hint pairing an unmatched card purchase with its same-account refund."""

    paired_line_id: int
    paired_booking_date: date
    paired_description: str
    role: RefundRole


def _refund_merchant_tokens(line: BankStatementLine) -> set[str]:
    text = " ".join(
        part for part in (line.counterparty_name, line.remittance, line.additional_info) if part
    )
    return {
        tok
        for tok in matching.words(text)
        if len(tok) >= 4 and not tok.isdigit() and tok not in _REFUND_NOISE
    }


def _short_refund_label(line: BankStatementLine) -> str:
    for part in (line.remittance, line.counterparty_name, line.additional_info):
        if part and part.strip():
            return " ".join(part.strip().split())[:120]
    return ""


def detect_refund_hints(
    lines: Sequence[BankStatementLine],
    *,
    exclude_line_ids: set[int] | frozenset[int] = frozenset(),
    target_line_ids: set[int] | None = None,
) -> dict[int, RefundPairHint]:
    """Spot likely same-account card refunds (exact opposite amount + same merchant <= 45d)."""
    outgoing: list[BankStatementLine] = []
    incoming: list[BankStatementLine] = []
    for line in lines:
        if line.is_matched or line.id in exclude_line_ids:
            continue
        if line.direction is CashFlowDirection.UT:
            outgoing.append(line)
        elif line.direction is CashFlowDirection.INN:
            incoming.append(line)
    if not outgoing or not incoming:
        return {}

    tokens_by_id = {ln.id: _refund_merchant_tokens(ln) for ln in (*outgoing, *incoming)}
    compact_by_id = {
        ln.id: matching._compact_alnum(
            " ".join(
                part for part in (ln.counterparty_name, ln.remittance, ln.additional_info) if part
            )
        )
        for ln in (*outgoing, *incoming)
    }

    in_by_key: dict[tuple[int, Decimal, str], list[BankStatementLine]] = {}
    for inc in incoming:
        key = (inc.bank_account_id, inc.amount.quantize(_ORE), (inc.currency or "NOK").upper())
        in_by_key.setdefault(key, []).append(inc)

    scored: list[tuple[int, int, int, BankStatementLine, BankStatementLine]] = []
    for out in outgoing:
        key = (out.bank_account_id, out.amount.quantize(_ORE), (out.currency or "NOK").upper())
        peers = in_by_key.get(key)
        if not peers:
            continue
        out_tokens = tokens_by_id[out.id]
        if not out_tokens:
            continue
        out_compact = compact_by_id[out.id]
        for inc in peers:
            day_diff = (inc.booking_date - out.booking_date).days
            if day_diff < 0 or day_diff > _REFUND_WINDOW_DAYS:
                continue
            inc_tokens = tokens_by_id[inc.id]
            inc_compact = compact_by_id[inc.id]
            if not (
                matching._words_match_bank(out_tokens, inc_tokens, inc_compact)
                or matching._words_match_bank(inc_tokens, out_tokens, out_compact)
            ):
                continue
            scored.append((day_diff, out.id, inc.id, out, inc))

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    used_out: set[int] = set()
    used_in: set[int] = set()
    hints: dict[int, RefundPairHint] = {}
    for _, _, _, out, inc in scored:
        if out.id in used_out or inc.id in used_in:
            continue
        used_out.add(out.id)
        used_in.add(inc.id)
        if target_line_ids is None or inc.id in target_line_ids:
            hints[inc.id] = RefundPairHint(
                paired_line_id=out.id,
                paired_booking_date=out.booking_date,
                paired_description=_short_refund_label(out),
                role="refusjon",
            )
        if target_line_ids is None or out.id in target_line_ids:
            hints[out.id] = RefundPairHint(
                paired_line_id=inc.id,
                paired_booking_date=inc.booking_date,
                paired_description=_short_refund_label(inc),
                role="opprinnelig_kjop",
            )
    return hints


async def suggest_refund_hints(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    exclude_line_ids: set[int] | frozenset[int] = frozenset(),
) -> dict[int, RefundPairHint]:
    """Detect same-account card refund hints across ``company`` within the 45-day window."""
    open_lines = [line for line in lines if not line.is_matched and line.id not in exclude_line_ids]
    if not open_lines:
        return {}
    account_ids = sorted({line.bank_account_id for line in open_lines})
    earliest = min(line.booking_date for line in open_lines) - timedelta(days=_REFUND_WINDOW_DAYS)
    latest = max(line.booking_date for line in open_lines) + timedelta(days=_REFUND_WINDOW_DAYS)
    pool = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.bank_account_id.in_(account_ids),
                BankStatementLine.booking_date >= earliest,
                BankStatementLine.booking_date <= latest,
                ~is_line_matched_clause(),
            )
            .options(selectinload(BankStatementLine.voucher_matches))
            .order_by(BankStatementLine.booking_date.desc(), BankStatementLine.id.desc())
            .limit(1000)
        )
    )
    by_id: dict[int, BankStatementLine] = {ln.id: ln for ln in pool}
    for ln in open_lines:
        by_id.setdefault(ln.id, ln)
    return detect_refund_hints(
        list(by_id.values()),
        exclude_line_ids=exclude_line_ids,
        target_line_ids={ln.id for ln in open_lines},
    )
