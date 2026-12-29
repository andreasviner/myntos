"""Which posted voucher a bank line is most likely the booking of.

Pure functions, like :mod:`.camt`: the service fetches the candidates and this
module ranks them, so the rule can be read and tested without a database.

**A suggestion is never a match.** Nothing here writes anything. The register
is the record, and a voucher becomes "the booking of this bank line" only when a
person confirms it: the same rule that keeps a model's proposal off the ledger
until somebody has looked at it. A ranked list is the most this can honestly
offer, because the evidence is circumstantial: the same amount, a date nearby,
a name that resembles another name.

**The amount and the direction are requirements, not points.** A voucher that
moved 1 249 kroner is not a weaker match for a 1 250 krone bank line; it is a
different payment, or the same payment booked wrong, and either way confirming
it would mark the account reconciled while the books are a krone off. Only
candidates that pass both are scored at all.

The rest is points, and each one comes with the sentence that earned it, so the
interface can say *why* rather than show a number nobody can check.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from myntos.core.i18n import is_english
from myntos.domain.ledger.cashflow import CashFlowDirection

# How far a voucher's date may sit from the bank's booking date. Lopsided on
# purpose: a card purchase is entered on the day of the receipt and booked by
# the bank one to five working days later, so the voucher is usually *earlier*.
# A voucher dated well after the money moved is the unusual case.
WINDOW_BEFORE = timedelta(days=14)
WINDOW_AFTER = timedelta(days=7)

# At or above this a suggestion is shown as likely; below it, as possible. The
# interface says which, and offers the confirm button on both: the person
# decides, and a threshold that hid the weaker ones would decide for them.
STRONG = 70

# Words that say what kind of company something is and nothing about which one.
# "Kontorland AS" and "KONTORLAND NORGE AS" are the same supplier; "AS" in
# common is not evidence that two names are.
_NOISE = frozenset(
    {
        "as",
        "asa",
        "ans",
        "da",
        "enk",
        "nuf",
        "sa",
        "ab",
        "ltd",
        "limited",
        "gmbh",
        "inc",
        "llc",
        "norge",
        "norway",
        "og",
        "and",
        "the",
        "betaling",
        "varekjop",
        "varekjøp",
        "overforing",
        "overføring",
        "giro",
        "nettgiro",
        "kort",
        "faktura",
    }
)
_WORD = re.compile(r"[0-9a-zæøå]+")
_COMPACT_STRIP_RE = re.compile(r"[^0-9a-zæøå]+")
_FOREIGN_IN_BANK_TEXT_RE = re.compile(
    r"\b(EUR|USD|GBP|SEK|DKK|CHF|CAD|AUD|PLN|JPY)\s+"
    r"(\d{1,3}(?:[\s\u00a0.]\d{3})+,\d{2}|\d{1,3}(?:,\d{3})+\.\d{2}|\d+[.,]\d{2})\b",
    re.IGNORECASE,
)
_FX_CARD_MIN_RATIO = Decimal("0.93")
_FX_CARD_MAX_RATIO = Decimal("1.12")
_MIN_COMPACT_WORD_LEN = 4


def _compact_alnum(text: str | None) -> str:
    if not text:
        return ""
    return _COMPACT_STRIP_RE.sub("", text.casefold())


def _words_match_bank(
    candidate_words: set[str],
    bank_words: set[str],
    compact_bank: str,
) -> bool:
    """True when candidate words match bank words or appear inside concatenated card names.

    Norwegian card feeds routinely concatenate merchant domains without spaces
    (for example ``ALIEXPRESSCOM`` instead of ``AliExpress`` or ``BAMBULAB``
    instead of ``Bambu Lab``). Matching tokens of length >= 4 against the
    punctuation-stripped bank string catches those without causing false hits
    on short acronyms.
    """
    if not candidate_words:
        return False
    if candidate_words & bank_words:
        return True
    if not compact_bank:
        return False
    return any(
        len(tok) >= _MIN_COMPACT_WORD_LEN and not tok.isdigit() and tok in compact_bank
        for tok in candidate_words
    )


def _parse_decimal_amount(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not parsed.is_finite() or parsed <= 0 or abs(parsed.adjusted()) > 15:
        return None
    try:
        return parsed.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def extract_foreign_amounts(text: str | None) -> list[tuple[str, Decimal]]:
    """Extract ``(CURRENCY, amount)`` pairs printed in card remittances (e.g. ``EUR 158.78``)."""
    if not text:
        return []
    found: list[tuple[str, Decimal]] = []
    for match in _FOREIGN_IN_BANK_TEXT_RE.finditer(text):
        amount = _parse_decimal_amount(match.group(2))
        if amount is not None:
            found.append((match.group(1).upper(), amount))
    return found


def _foreign_amount_matches(
    bank_foreigns: Sequence[tuple[str, Decimal]],
    *,
    amount: Decimal,
    currency: str | None = None,
) -> tuple[str, Decimal] | None:
    target_ccy = currency.upper() if currency else None
    for ccy, bank_amt in bank_foreigns:
        if target_ccy is not None and ccy != target_ccy:
            continue
        if abs(bank_amt - amount) <= Decimal("0.02"):
            return (ccy, bank_amt)
    return None


@dataclass(frozen=True)
class LineFacts:
    """What the bank says about one movement: the half of the match we trust."""

    booking_date: date
    amount: Decimal
    direction: CashFlowDirection
    counterparty_name: str | None
    remittance: str | None
    kid: str | None
    additional_info: str | None


@dataclass(frozen=True)
class Candidate:
    """A posted voucher read back as a payment through the bank account."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    gross_amount: Decimal
    direction: CashFlowDirection
    description: str
    party_name: str | None
    type_code: str | None


@dataclass(frozen=True)
class Suggestion:
    candidate: Candidate
    score: int
    reasons: tuple[str, ...]

    @property
    def strong(self) -> bool:
        return self.score >= STRONG


def words(text: str | None) -> set[str]:
    """The words in ``text`` that could tell one counterparty from another."""
    if not text:
        return set()
    return {w for w in _WORD.findall(text.lower()) if len(w) >= 3 and w not in _NOISE}


def in_window(line: LineFacts, on: date) -> bool:
    return line.booking_date - WINDOW_BEFORE <= on <= line.booking_date + WINDOW_AFTER


def score(
    line: LineFacts,
    candidate: Candidate,
    *,
    preferred_voucher_id: int | None = None,
) -> Suggestion | None:
    """Rank one candidate against one line, or ``None`` if it cannot be the one."""
    if candidate.direction is not line.direction or candidate.gross_amount != line.amount:
        return None
    en = is_english()
    if preferred_voucher_id is not None and candidate.voucher_id == preferred_voucher_id:
        return Suggestion(
            candidate=candidate,
            score=100,
            reasons=(
                "Matches completed PSD2 payment in Myntos"
                if en
                else "Matcher utført PSD2-betaling i Myntos",
            ),
        )
    if not in_window(line, candidate.occurred_on):
        return None

    points = 30
    reasons = ["Same amount and direction" if en else "Samme beløp og retning"]

    days = abs((candidate.occurred_on - line.booking_date).days)
    if days == 0:
        points += 30
        reasons.append("Same date" if en else "Samme dato")
    elif days <= 3:
        points += 20
        reasons.append(
            f"{days} day{'s' if days > 1 else ''} from the bank booking date"
            if en
            else f"{days} dag{'er' if days > 1 else ''} fra bokføringsdatoen i banken"
        )
    elif days <= 7:
        points += 10
        reasons.append(
            f"{days} days from the bank booking date"
            if en
            else f"{days} dager fra bokføringsdatoen i banken"
        )

    entered = words(candidate.description) | words(candidate.party_name)
    bank_name = words(line.counterparty_name)
    compact_bank_name = _compact_alnum(line.counterparty_name)
    if bank_name and _words_match_bank(entered, bank_name, compact_bank_name):
        points += 30
        reasons.append(
            "Bank counterparty name matches the voucher"
            if en
            else "Navnet i banken stemmer med bilaget"
        )
    else:
        # The bank's free text is where a card purchase names the shop, and the
        # payer's message is where a customer names the invoice. Weaker than a
        # name the bank put in the counterparty field, because both are prose.
        said = words(line.remittance) | words(line.additional_info)
        compact_said = _compact_alnum(
            " ".join(part for part in (line.remittance, line.additional_info) if part)
        )
        if _words_match_bank(entered, said, compact_said):
            points += 15
            reasons.append(
                "Bank text matches the voucher description"
                if en
                else "Teksten i banken går igjen i bilaget"
            )

    if line.kid and line.kid in candidate.description:
        points += 30
        reasons.append(
            "KID reference appears in the description" if en else "KID-en står i beskrivelsen"
        )

    return Suggestion(candidate=candidate, score=min(points, 100), reasons=tuple(reasons))


def rank(
    line: LineFacts,
    candidates: list[Candidate],
    *,
    limit: int = 3,
    preferred_voucher_id: int | None = None,
) -> list[Suggestion]:
    """The best few candidates for ``line``, best first.

    Ties go to a PSD2-linked voucher first, then to the voucher closest in date
    and then to the older id, so the order is stable between two loads of the
    same page; a list that reshuffled itself would make the person wonder what
    had changed.
    """
    scored = [
        s
        for s in (score(line, c, preferred_voucher_id=preferred_voucher_id) for c in candidates)
        if s is not None
    ]
    scored.sort(
        key=lambda s: (
            -s.score,
            0
            if (preferred_voucher_id is not None and s.candidate.voucher_id == preferred_voucher_id)
            else 1,
            abs((s.candidate.occurred_on - line.booking_date).days),
            s.candidate.voucher_id,
        )
    )
    return scored[:limit]


@dataclass(frozen=True)
class SupplierInvoiceCandidate:
    """An open supplier invoice that an outgoing bank line might be paying."""

    supplier_invoice_id: int
    invoice_number: str
    supplier_name: str
    invoice_date: date
    due_date: date
    gross_amount: Decimal
    outstanding: Decimal
    payment_reference: str | None
    payment_state: str


@dataclass(frozen=True)
class SupplierInvoiceSuggestion:
    candidate: SupplierInvoiceCandidate
    score: int
    reasons: tuple[str, ...]

    @property
    def strong(self) -> bool:
        return self.score >= STRONG


def _norm_ref(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", "", value).strip().lower()


def score_supplier_invoice(
    line: LineFacts,
    candidate: SupplierInvoiceCandidate,
    *,
    preferred_supplier_invoice_id: int | None = None,
) -> SupplierInvoiceSuggestion | None:
    """Score one open supplier invoice against one outgoing bank line.

    Refuses incoming lines and amounts higher than what remains open on the
    bill, matching the settlement rules in :mod:`myntos.domain.leverandor.service`.
    """
    if line.direction is not CashFlowDirection.UT:
        return None
    if line.amount > candidate.outstanding:
        return None
    en = is_english()
    if (
        preferred_supplier_invoice_id is not None
        and candidate.supplier_invoice_id == preferred_supplier_invoice_id
    ):
        return SupplierInvoiceSuggestion(
            candidate=candidate,
            score=100,
            reasons=(
                "Paid directly via PSD2 in Myntos" if en else "Betalt direkte via PSD2 i Myntos",
            ),
        )

    points = 0
    reasons: list[str] = []

    line_kid = _norm_ref(line.kid)
    cand_ref = _norm_ref(candidate.payment_reference)
    kid_matched = bool(line_kid and cand_ref and line_kid == cand_ref)
    if kid_matched:
        points += 70
        reasons.append(
            "KID reference matches the supplier invoice"
            if en
            else "KID-en stemmer med leverandørfakturaen"
        )

    exact_amount = line.amount == candidate.outstanding
    if exact_amount:
        points += 40
        reasons.append(
            "Same amount as outstanding on the supplier invoice"
            if en
            else "Samme beløp som utestående på leverandørfakturaen"
        )

    inv_no = candidate.invoice_number.strip().lower()
    bank_text = " ".join(part for part in (line.remittance, line.additional_info) if part).lower()
    inv_no_matched = bool(len(inv_no) >= 3 and inv_no in bank_text)
    if inv_no_matched:
        points += 30
        reasons.append(
            "Invoice number appears in the bank text"
            if en
            else "Fakturanummeret står i bankteksten"
        )

    supplier_words = words(candidate.supplier_name)
    bank_words = (
        words(line.counterparty_name) | words(line.remittance) | words(line.additional_info)
    )
    compact_bank = _compact_alnum(
        " ".join(
            part for part in (line.counterparty_name, line.remittance, line.additional_info) if part
        )
    )
    name_matched = _words_match_bank(supplier_words, bank_words, compact_bank)
    if name_matched:
        points += 30
        reasons.append(
            "Supplier name matches the bank line"
            if en
            else "Leverandørnavnet stemmer med banklinjen"
        )

    if not (kid_matched or exact_amount or (name_matched and inv_no_matched)):
        return None

    days_from_due = abs((line.booking_date - candidate.due_date).days)
    if days_from_due <= 14:
        points += 10
        reasons.append("Paid near the due date" if en else "Betalt nær forfallsdato")

    return SupplierInvoiceSuggestion(
        candidate=candidate, score=min(points, 100), reasons=tuple(reasons)
    )


def rank_supplier_invoices(
    line: LineFacts,
    candidates: list[SupplierInvoiceCandidate],
    *,
    limit: int = 3,
    preferred_supplier_invoice_id: int | None = None,
) -> list[SupplierInvoiceSuggestion]:
    """The best few open supplier invoices for an outgoing bank line, best first."""
    scored = [
        s
        for s in (
            score_supplier_invoice(
                line, c, preferred_supplier_invoice_id=preferred_supplier_invoice_id
            )
            for c in candidates
        )
        if s is not None
    ]
    scored.sort(
        key=lambda s: (
            -s.score,
            0
            if (
                preferred_supplier_invoice_id is not None
                and s.candidate.supplier_invoice_id == preferred_supplier_invoice_id
            )
            else 1,
            abs((line.booking_date - s.candidate.due_date).days),
            s.candidate.supplier_invoice_id,
        )
    )
    return scored[:limit]


_MIN_TEXT_KID_DIGITS = 5


def _text_has_kid(bank_text: str, norm_kid: str) -> bool:
    if not bank_text or len(norm_kid) < _MIN_TEXT_KID_DIGITS or not norm_kid.isdigit():
        return False
    return re.search(rf"(?<!\d){re.escape(norm_kid)}(?!\d)", bank_text) is not None


@dataclass(frozen=True)
class IncomingEhfCandidate:
    """An unhandled incoming EHF invoice or credit note (``status=ny``) in Mottatt."""

    incoming_id: int
    document_type: str  # "faktura" | "kreditnota"
    invoice_number: str
    seller_name: str
    seller_orgnr: str | None
    issue_date: date | None
    due_date: date | None
    currency: str
    gross_amount: Decimal
    payment_reference: str | None
    suggested_tax_code: str
    suggested_party_id: int | None
    received_on: date


@dataclass(frozen=True)
class IncomingEhfSuggestion:
    candidate: IncomingEhfCandidate
    score: int
    reasons: tuple[str, ...]

    @property
    def strong(self) -> bool:
        return self.score >= STRONG


def _ehf_min_days(line: LineFacts, candidate: IncomingEhfCandidate) -> int:
    refs = [d for d in (candidate.due_date, candidate.issue_date, candidate.received_on) if d]
    return min((abs((line.booking_date - ref).days) for ref in refs), default=999)


def score_incoming_ehf(
    line: LineFacts,
    candidate: IncomingEhfCandidate,
) -> IncomingEhfSuggestion | None:
    """Score one unhandled incoming EHF against one unmatched bank line."""
    expected_direction = (
        CashFlowDirection.INN if candidate.document_type == "kreditnota" else CashFlowDirection.UT
    )
    if line.direction is not expected_direction:
        return None

    en = is_english()
    points = 0
    reasons: list[str] = []

    bank_text = " ".join(part for part in (line.remittance, line.additional_info) if part)
    bank_text_lower = bank_text.lower()
    line_kid = _norm_ref(line.kid)
    cand_ref = _norm_ref(candidate.payment_reference)
    kid_matched = bool(
        cand_ref and ((line_kid and line_kid == cand_ref) or _text_has_kid(bank_text, cand_ref))
    )
    if kid_matched:
        points += 70
        reasons.append(
            "KID reference matches the received EHF" if en else "KID-en stemmer med mottatt EHF"
        )

    is_nok = (candidate.currency or "NOK").upper() == "NOK"
    exact_amount = is_nok and abs(candidate.gross_amount) == line.amount
    if exact_amount:
        points += 40
        reasons.append("Same amount as the received EHF" if en else "Samme beløp som mottatt EHF")
    else:
        bank_foreigns = extract_foreign_amounts(bank_text)
        fx_hit = (
            _foreign_amount_matches(
                bank_foreigns,
                amount=abs(candidate.gross_amount),
                currency=candidate.currency,
            )
            if not is_nok and bank_foreigns
            else None
        )
        if fx_hit is not None:
            exact_amount = True
            ccy, amt = fx_hit
            points += 45
            reasons.append(
                f"Same foreign currency amount ({ccy} {amt}) as in the bank text"
                if en
                else f"Samme valutabeløp ({ccy} {amt}) som i bankteksten"
            )

    inv_no = candidate.invoice_number.strip().lower()
    inv_no_matched = bool(len(inv_no) >= 3 and inv_no in bank_text_lower)
    if inv_no_matched:
        points += 30
        reasons.append(
            "Invoice number appears in the bank text"
            if en
            else "Fakturanummeret står i bankteksten"
        )

    seller_words = words(candidate.seller_name)
    bank_words = (
        words(line.counterparty_name) | words(line.remittance) | words(line.additional_info)
    )
    compact_bank = _compact_alnum(
        " ".join(
            part for part in (line.counterparty_name, line.remittance, line.additional_info) if part
        )
    )
    name_matched = _words_match_bank(seller_words, bank_words, compact_bank)
    if name_matched:
        points += 30
        reasons.append(
            "Supplier name matches the bank line"
            if en
            else "Leverandørnavnet stemmer med banklinjen"
        )

    if not (kid_matched or exact_amount or (name_matched and inv_no_matched)):
        return None

    min_days = _ehf_min_days(line, candidate)
    # Require reasonable date proximity when exact NOK amount is the only signal
    # so an unrelated old EHF with a round number is not matched months later.
    if exact_amount and not (kid_matched or name_matched or inv_no_matched) and min_days > 45:
        return None

    date_refs = [d for d in (candidate.issue_date, candidate.due_date) if d is not None]
    best_doc_days = min((abs((line.booking_date - ref).days) for ref in date_refs), default=999)
    if best_doc_days <= 3:
        points += 15
        reasons.append(
            "Paid near the invoice or due date" if en else "Betalt nær faktura- eller forfallsdato"
        )
    elif best_doc_days <= 14:
        points += 10
        reasons.append(
            "Paid near the invoice or due date" if en else "Betalt nær faktura- eller forfallsdato"
        )

    return IncomingEhfSuggestion(
        candidate=candidate, score=min(points, 100), reasons=tuple(reasons)
    )


def rank_incoming_ehf(
    line: LineFacts,
    candidates: list[IncomingEhfCandidate],
    *,
    limit: int = 3,
) -> list[IncomingEhfSuggestion]:
    """The best few unhandled incoming EHF documents for ``line``, best first."""
    scored = [s for s in (score_incoming_ehf(line, c) for c in candidates) if s is not None]
    scored.sort(
        key=lambda s: (
            -s.score,
            _ehf_min_days(line, s.candidate),
            s.candidate.incoming_id,
        )
    )
    return scored[:limit]


@dataclass(frozen=True)
class IncomingMailCandidate:
    """An unhandled e-mail or uploaded receipt (``status=ny``) in Mottatt."""

    mail_id: int
    source_kind: str  # "epost" | "opplasting"
    filename: str
    content_type: str
    subject: str
    sender_name: str | None
    sender_email: str
    sender_trust: str
    security_warnings: tuple[str, ...]
    received_at: datetime
    hint_gross_amount: Decimal | None
    hint_date: date | None
    hint_vendor: str | None
    hint_invoice_number: str | None
    hint_kid: str | None
    hint_is_credit_note: bool
    hint_currency: str | None = None
    hint_foreign_amount: Decimal | None = None
    hint_type_code: str | None = None
    hint_tax_code: str | None = None
    hint_description: str | None = None

    @property
    def received_on(self) -> date:
        return self.received_at.date()


@dataclass(frozen=True)
class IncomingMailSuggestion:
    candidate: IncomingMailCandidate
    score: int
    reasons: tuple[str, ...]

    @property
    def strong(self) -> bool:
        return self.score >= STRONG


def _mail_days(line: LineFacts, candidate: IncomingMailCandidate) -> int:
    ref = candidate.hint_date or candidate.received_on
    return abs((line.booking_date - ref).days)


def score_incoming_mail(
    line: LineFacts,
    candidate: IncomingMailCandidate,
) -> IncomingMailSuggestion | None:
    """Score one unhandled Mottatt e-mail/uploaded document against one unmatched bank line."""
    expected_direction = (
        CashFlowDirection.INN if candidate.hint_is_credit_note else CashFlowDirection.UT
    )
    if line.direction is not expected_direction:
        return None

    en = is_english()
    bank_text = " ".join(part for part in (line.remittance, line.additional_info) if part)
    bank_text_lower = bank_text.lower()

    line_kid = _norm_ref(line.kid)
    cand_kid = _norm_ref(candidate.hint_kid)
    kid_matched = bool(
        cand_kid and ((line_kid and line_kid == cand_kid) or _text_has_kid(bank_text, cand_kid))
    )

    bank_foreigns = extract_foreign_amounts(bank_text)
    cand_ccy = (candidate.hint_currency or "").strip().upper() or None
    fx_exact_hit: tuple[str, Decimal] | None = None
    if bank_foreigns:
        if candidate.hint_foreign_amount is not None:
            fx_exact_hit = _foreign_amount_matches(
                bank_foreigns,
                amount=abs(candidate.hint_foreign_amount),
                currency=cand_ccy if cand_ccy and cand_ccy != "NOK" else None,
            )
        elif candidate.hint_gross_amount is not None and cand_ccy and cand_ccy != "NOK":
            fx_exact_hit = _foreign_amount_matches(
                bank_foreigns,
                amount=abs(candidate.hint_gross_amount),
                currency=cand_ccy,
            )

    exact_nok_amount = (
        candidate.hint_gross_amount is not None
        and candidate.hint_gross_amount == line.amount
        and (cand_ccy is None or cand_ccy == "NOK")
    )
    # Foreign-currency receipts analyzed via Norges Bank mid-rate store an
    # estimated NOK gross_amount that naturally differs from the actual card
    # debit by ~1.5-5 % FX spread/fees. Allow those through when the bank text
    # itself prints a foreign currency (e.g. "EUR 158.78 ... Kurs: 10.7079").
    fx_estimated_nok_hit = False
    if (
        not exact_nok_amount
        and fx_exact_hit is None
        and bank_foreigns
        and candidate.hint_gross_amount is not None
        and candidate.hint_gross_amount > 0
    ):
        ratio = line.amount / candidate.hint_gross_amount
        if _FX_CARD_MIN_RATIO <= ratio <= _FX_CARD_MAX_RATIO:
            fx_estimated_nok_hit = True

    # When a deterministic NOK total was extracted and disagrees with the bank
    # line (without a matching KID or foreign-currency conversion), refuse
    # rather than suggesting the wrong bill.
    if (
        candidate.hint_gross_amount is not None
        and not exact_nok_amount
        and fx_exact_hit is None
        and not fx_estimated_nok_hit
        and not kid_matched
    ):
        return None

    points = 0
    reasons: list[str] = []

    if kid_matched:
        points += 65
        reasons.append(
            "KID reference matches the document in Mottatt"
            if en
            else "KID-en stemmer med dokumentet i Mottatt"
        )

    exact_amount = exact_nok_amount or fx_exact_hit is not None
    if exact_nok_amount:
        points += 45
        reasons.append(
            "Same amount as read from the document" if en else "Samme beløp som lest fra dokumentet"
        )
    elif fx_exact_hit is not None:
        ccy, amt = fx_exact_hit
        points += 55
        reasons.append(
            f"Same foreign currency amount ({ccy} {amt}) as in the bank text"
            if en
            else f"Samme valutabeløp ({ccy} {amt}) som i bankteksten"
        )
    elif fx_estimated_nok_hit:
        points += 35
        reasons.append(
            "Amount matches the bank's currency conversion"
            if en
            else "Beløpet stemmer med valutakursen fra banken"
        )

    inv_no = (candidate.hint_invoice_number or "").strip().lower()
    inv_no_matched = bool(len(inv_no) >= 3 and inv_no in bank_text_lower)
    if inv_no_matched:
        points += 30
        reasons.append(
            "Invoice number appears in the bank text"
            if en
            else "Fakturanummeret står i bankteksten"
        )

    bank_words = (
        words(line.counterparty_name) | words(line.remittance) | words(line.additional_info)
    )
    compact_bank = _compact_alnum(
        " ".join(
            part for part in (line.counterparty_name, line.remittance, line.additional_info) if part
        )
    )
    vendor_words = words(candidate.hint_vendor) | words(candidate.sender_name)
    meta_words = words(candidate.subject) | words(candidate.filename)

    name_matched = False
    if _words_match_bank(vendor_words, bank_words, compact_bank):
        name_matched = True
        points += 30
        reasons.append(
            "Name matches the received document" if en else "Navnet stemmer med mottatt bilag"
        )
    elif _words_match_bank(meta_words, bank_words, compact_bank):
        name_matched = True
        points += 20
        reasons.append(
            "Text matches the subject or filename in Mottatt"
            if en
            else "Teksten stemmer med emne eller filnavn i Mottatt"
        )

    days = _mail_days(line, candidate)
    eligible = (
        kid_matched
        or (exact_amount and (name_matched or inv_no_matched or days <= 45))
        or (fx_estimated_nok_hit and (name_matched or inv_no_matched or days <= 14))
        or (inv_no_matched and days <= 45)
        or (name_matched and days <= 30)
    )
    if not eligible:
        return None

    if candidate.hint_date is not None:
        if days == 0:
            points += 20
            reasons.append("Same date as the document" if en else "Samme dato som dokumentet")
        elif days <= 14:
            points += 15 if days <= 5 else 10
            reasons.append("Near the document date" if en else "Nær dokumentdatoen")
    elif days <= 3:
        points += 15
        reasons.append("Received close to the bank date" if en else "Mottatt rett ved bankdatoen")
    elif days <= 10:
        points += 10
        reasons.append("Received near the bank date" if en else "Mottatt i nærheten av bankdatoen")

    return IncomingMailSuggestion(
        candidate=candidate, score=min(points, 100), reasons=tuple(reasons)
    )


def rank_incoming_mails(
    line: LineFacts,
    candidates: list[IncomingMailCandidate],
    *,
    limit: int = 3,
) -> list[IncomingMailSuggestion]:
    """The best few unhandled Mottatt e-mail/uploaded documents for ``line``, best first."""
    scored = [s for s in (score_incoming_mail(line, c) for c in candidates) if s is not None]
    scored.sort(
        key=lambda s: (
            -s.score,
            _mail_days(line, s.candidate),
            s.candidate.mail_id,
        )
    )
    return scored[:limit]
