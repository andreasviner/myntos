"""English-to-Norwegian query expansion for Kontohjelp search.

The Kontohjelp catalogue (``catalogue.py``) and NS 4102 account descriptions
are written in Norwegian Bokmål, while Myntos also offers a full English UI.
Without query expansion, English searches like «UK freelance consultants»,
«cross-border GBP invoice», or «reverse charge VAT» returned zero scenarios.

This module maps common English accounting phrases and terms to Norwegian
search tokens grouped per input concept so multi-word queries preserve ranking
precision and never penalise Norwegian queries.
"""

from __future__ import annotations

from collections.abc import Sequence

# Strictly unambiguous English filler words that never collide with Norwegian
# accounting words (never include «as», «for», «to», «om», «ut», «inn», «av»).
_ENGLISH_STOP_WORDS: frozenset[str] = frozenset(
    {
        "about",
        "also",
        "and",
        "are",
        "based",
        "can",
        "could",
        "does",
        "from",
        "have",
        "here",
        "how",
        "into",
        "more",
        "much",
        "must",
        "need",
        "our",
        "should",
        "some",
        "support",
        "system",
        "that",
        "the",
        "their",
        "them",
        "there",
        "they",
        "this",
        "use",
        "used",
        "using",
        "want",
        "what",
        "when",
        "where",
        "which",
        "with",
        "would",
        "your",
    }
)

# Multi-word English phrases checked against the normalized query text.
_ENGLISH_PHRASE_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reverse charge", ("omvendt", "avgiftsplikt")),
    ("cross border", ("utland", "utenlandsk", "valuta")),
    ("cross-border", ("utland", "utenlandsk", "valuta")),
    ("united kingdom", ("storbritannia", "uk", "utland")),
    ("great britain", ("storbritannia", "uk", "utland")),
    ("foreign exchange", ("valuta", "valutagevinst", "valutatap")),
    ("exchange rate", ("valutakurs", "valuta", "norges")),
    ("home office", ("hjemmekontor",)),
    ("credit note", ("kreditnota",)),
    ("bank fee", ("bankgebyr",)),
    ("bank fees", ("bankgebyr",)),
    ("vat return", ("mva", "melding")),
    ("tax return", ("skattemelding",)),
    ("annual accounts", ("årsregnskap",)),
    ("shareholder register", ("aksjonærregisteroppgaven",)),
    ("fixed asset", ("driftsmiddel",)),
    ("fixed assets", ("driftsmiddel",)),
    ("bad debt", ("tap", "fordring")),
    ("opening balance", ("inngående", "balanse")),
    ("year end", ("årsavslutning",)),
    ("year-end", ("årsavslutning",)),
    ("overtime meal", ("overtidsmat",)),
    ("overtime food", ("overtidsmat",)),
    ("holiday pay", ("feriepenger",)),
    ("per diem", ("diett",)),
    ("cash flow", ("likviditet",)),
    ("chart of accounts", ("kontoplan",)),
    ("import vat", ("innførselsmva", "vareimport")),
    ("withholding tax", ("forskuddstrekk",)),
    ("employer contribution", ("arbeidsgiveravgift",)),
    ("bank reconciliation", ("bankavstemming",)),
)

# Single-word English accounting & cross-border terms -> Norwegian equivalents.
_ENGLISH_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    # Cross-border, countries, currencies, FX
    "uk": ("storbritannia", "utland", "utenlandsk"),
    "britain": ("storbritannia", "utland"),
    "british": ("storbritannia", "utland"),
    "gbp": ("valuta", "utland", "storbritannia"),
    "pound": ("gbp", "valuta"),
    "pounds": ("gbp", "valuta"),
    "eur": ("valuta", "utland"),
    "euro": ("eur", "valuta"),
    "usd": ("valuta", "utland"),
    "dollar": ("usd", "valuta"),
    "dollars": ("usd", "valuta"),
    "foreign": ("utland", "utenlandsk"),
    "abroad": ("utland", "utenlandsk"),
    "overseas": ("utland", "utenlandsk"),
    "international": ("utland", "utenlandsk"),
    "currency": ("valuta", "valutagevinst", "valutatap"),
    "fx": ("valuta", "valutagevinst", "valutatap"),
    "exchange": ("valuta", "valutakurs"),
    "export": ("eksport", "utførsel", "utland"),
    "exports": ("eksport", "utførsel"),
    "exporting": ("eksport", "utførsel"),
    "import": ("vareimport", "innførselsmva", "utland"),
    "imports": ("vareimport", "innførselsmva"),
    "importing": ("vareimport", "innførselsmva"),
    "customs": ("toll", "innførselsmva", "vareimport"),
    "swift": ("iban", "bic", "valuta"),
    "wire": ("iban", "bank", "utland"),
    # Consultants, freelancers, suppliers, customers
    "freelance": ("frilansere", "frilanser", "konsulent", "fremmed"),
    "freelancer": ("frilansere", "frilanser", "konsulent", "fremmed"),
    "freelancers": ("frilansere", "frilanser", "konsulent", "fremmed"),
    "contractor": ("konsulenttjenester", "konsulent", "underleverandør", "fremmed"),
    "contractors": ("konsulenttjenester", "konsulent", "underleverandør", "fremmed"),
    "consultant": ("konsulenttjenester", "konsulent", "fremmed", "rådgivning"),
    "consultants": ("konsulenttjenester", "konsulent", "fremmed", "rådgivning"),
    "consulting": ("konsulenttjenester", "konsulent", "fremmed", "rådgivning"),
    "supplier": ("leverandør", "leverandørgjeld"),
    "suppliers": ("leverandør", "leverandørgjeld"),
    "vendor": ("leverandør", "leverandørgjeld"),
    "vendors": ("leverandør", "leverandørgjeld"),
    "customer": ("kunde", "kundefordringer"),
    "customers": ("kunde", "kundefordringer"),
    "client": ("kunde",),
    "clients": ("kunde",),
    # Core invoicing, VAT, tax, bookkeeping
    "invoice": ("faktura", "salgsinntekt"),
    "invoices": ("faktura", "salgsinntekt"),
    "invoicing": ("faktura", "salgsinntekt"),
    "billing": ("faktura", "salgsinntekt"),
    "vat": ("mva", "merverdiavgift"),
    "tax": ("skatt", "forskuddsskatt"),
    "taxes": ("skatt", "forskuddsskatt"),
    "payment": ("betaling", "oppgjør"),
    "payments": ("betaling", "oppgjør"),
    "receipt": ("bilag", "kvittering"),
    "receipts": ("bilag", "kvittering"),
    "voucher": ("bilag",),
    "vouchers": ("bilag",),
    "ledger": ("hovedbok",),
    "balance": ("balanse", "saldobalanse"),
    "equity": ("egenkapital",),
    "revenue": ("salgsinntekt", "inntekt"),
    "sales": ("salgsinntekt", "salg"),
    "income": ("inntekt", "salgsinntekt"),
    "expense": ("kostnad", "utlegg"),
    "expenses": ("kostnad", "utlegg"),
    "gain": ("gevinst", "valutagevinst"),
    "loss": ("tap", "valutatap"),
    "dividend": ("utbytte",),
    "dividends": ("utbytte",),
    "payroll": ("lønn", "melding"),
    "salary": ("lønn",),
    "wages": ("lønn",),
    "pension": ("otp", "pensjon"),
    "vacation": ("feriepenger",),
    "rent": ("husleie", "leie"),
    "software": ("programvare", "saas"),
    "cloud": ("skytjenester", "programvare"),
    "subscription": ("programvare", "abonnement"),
    "marketing": ("markedsføring", "reklame"),
    "advertising": ("annonsering", "reklame"),
    "ads": ("annonsering", "markedsføring"),
    "travel": ("reise", "diett"),
    "hotel": ("hotell", "overnatting"),
    "flight": ("fly", "reise"),
    "mileage": ("kjørebok", "km"),
    "car": ("bil", "firmabil"),
    "fuel": ("drivstoff", "bil"),
    "insurance": ("forsikring",),
    "lawyer": ("advokat", "juridisk"),
    "legal": ("advokat", "juridisk"),
    "accountant": ("regnskapsfører",),
    "auditor": ("revisor",),
    "equipment": ("utstyr", "inventar"),
    "computer": ("pc", "datautstyr"),
    "phone": ("telefon", "mobil"),
    "depreciation": ("avskrivning", "driftsmiddel"),
    "asset": ("driftsmiddel", "eiendeler"),
    "assets": ("driftsmiddel", "eiendeler"),
    "accrual": ("periodisering",),
    "accruals": ("periodisering",),
    "prepayment": ("forskudd", "periodisering"),
    "loan": ("lån", "renter"),
    "interest": ("rente", "renteinntekt", "rentekostnad"),
    "gift": ("gaver", "gave"),
    "gifts": ("gaver", "gave"),
    "entertainment": ("representasjon", "kundemiddag"),
    "representation": ("representasjon",),
    "dinner": ("kundemiddag", "representasjon"),
    "lunch": ("kundemiddag", "møtemat"),
    "coffee": ("kaffe", "møtemat"),
    "overtime": ("overtidsmat", "overtid"),
    "shipping": ("frakt", "transport"),
    "freight": ("frakt", "transport"),
    "postage": ("porto",),
    "course": ("kurs", "konferanse"),
    "conference": ("konferanse", "kurs"),
    "electricity": ("strøm",),
    "cleaning": ("renhold",),
    "maintenance": ("vedlikehold",),
    "shareholder": ("aksjonærregisteroppgaven", "aksjekapital"),
    "shareholders": ("aksjonærregisteroppgaven", "aksjekapital"),
    "farming": ("landbruk",),
    "agriculture": ("landbruk",),
}


def expand_query_token_groups(
    tokens: Sequence[str], normalized_query: str
) -> tuple[tuple[str, ...], ...]:
    """Build per-concept token groups combining raw tokens with English synonyms.

    Each returned group represents one user search concept: the scorer takes the
    highest match among the group's variants, so English queries score cleanly
    without inflating scores or harming Norwegian queries.
    """
    if not tokens:
        return ()

    # Drop unambiguous English filler words when substantive tokens are present.
    substantive = [tok for tok in tokens if tok not in _ENGLISH_STOP_WORDS]
    active_tokens = substantive if substantive else list(tokens)

    groups: list[tuple[str, ...]] = []
    seen_groups: set[tuple[str, ...]] = set()

    for tok in active_tokens:
        variants = (tok, *_ENGLISH_TOKEN_SYNONYMS.get(tok, ()))
        deduped = tuple(dict.fromkeys(variants))
        if deduped not in seen_groups:
            seen_groups.add(deduped)
            groups.append(deduped)

    # Add phrase-level concepts (e.g. "reverse charge" -> omvendt + avgiftsplikt).
    for phrase, mapped in _ENGLISH_PHRASE_SYNONYMS:
        if phrase in normalized_query:
            for extra in mapped:
                extra_group = (extra,)
                if extra_group not in seen_groups and not any(extra in g for g in groups):
                    seen_groups.add(extra_group)
                    groups.append(extra_group)

    return tuple(groups)
