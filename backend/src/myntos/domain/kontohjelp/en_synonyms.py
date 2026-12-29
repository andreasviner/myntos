"""English-to-Norwegian query expansion and stop-word filtering for Kontohjelp.

The Kontohjelp catalogue (``catalogue.py``) and NS 4102 account descriptions
are written in Norwegian Bokmål, while Myntos also offers a full English UI.
Without query expansion, English searches like «UK freelance consultants»,
«cross-border GBP invoice», or «reverse charge VAT» returned zero scenarios.

This module matches multi-word English and Norwegian phrases *before* stripping
grammatical stop words (so beginner queries like «kan jeg ta ut penger fra
selskapet» keep the intent of «ta ut penger» while dropping filler words like
«kan», «jeg», «fra», «ta», «ut» and «kjøpte»). Each returned tuple is one
search concept whose synonyms are OR-scored so ranking stays sharp for both
Norwegian and English queries.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_WORD_SPLIT_RE = re.compile(r"[\W_]+")

# Strictly unambiguous grammatical filler words that never carry accounting
# meaning on their own when substantive tokens are present. Never include
# legal-form or domain abbreviations such as «as», «enk», «mva», «nav», «uk»,
# «km», «pc», «inn» or «ikke».
_STOP_WORDS: frozenset[str] = frozenset(
    {
        # English filler words
        "about",
        "also",
        "and",
        "are",
        "based",
        "bought",
        "buy",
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
        # Norwegian grammatical filler words and generic beginner question verbs:
        # without filtering these, natural-language queries like «kjøpte fra kina»
        # or «for en forening som har både ...» collide with unrelated words such
        # as «innkjøpte», «frakt» or «forskuddsskatt».
        "av",
        "bokføre",
        "bokføres",
        "både",
        "bør",
        "de",
        "den",
        "denne",
        "det",
        "dette",
        "disse",
        "du",
        "ei",
        "eller",
        "en",
        "er",
        "et",
        "for",
        "fra",
        "føre",
        "fører",
        "føres",
        "ført",
        "gjorde",
        "gjore",
        "gjøre",
        "hadde",
        "har",
        "hva",
        "hvem",
        "hvilke",
        "hvilken",
        "hvilket",
        "hvor",
        "hvordan",
        "hvorfor",
        "i",
        "jeg",
        "kan",
        "kjope",
        "kjopt",
        "kjopte",
        "kjøpe",
        "kjøpt",
        "kjøpte",
        "man",
        "med",
        "min",
        "mine",
        "mitt",
        "må",
        "og",
        "om",
        "opp",
        "pa",
        "på",
        "seg",
        "skal",
        "som",
        "ta",
        "tatt",
        "til",
        "tok",
        "ut",
        "var",
        "ved",
        "vi",
        "vil",
        "å",
    }
)

# Multi-word Norwegian beginner phrases checked on word boundaries BEFORE
# stop-word stripping, ordered longest-first so specific phrases win over
# broader fallbacks. Each phrase maps to one or more OR-synonym concept groups.
_NORWEGIAN_PHRASE_SYNONYMS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    ("ta ut penger", (("uttak", "privatuttak", "utbytte", "lønn"),)),
    ("ta ut lønn", (("lønn", "fastlønn", "5000"),)),
    ("ta ut lonn", (("lønn", "fastlønn", "5000"),)),
    ("ta ut utbytte", (("utbytte", "8920", "2800"),)),
    ("ta ut", (("uttak", "privatuttak", "utbytte"),)),
    ("lånt penger", (("lån", "banklån", "2220", "8150"),)),
    ("ta opp lån", (("lån", "banklån", "2220", "8150"),)),
    ("tok opp lån", (("lån", "banklån", "2220", "8150"),)),
    ("tatt opp lån", (("lån", "banklån", "2220", "8150"),)),
    ("dele opp", (("sammensatt", "splitt"),)),
    ("for sen levering", (("tvangsmulkt", "forsinkelsesgebyr"),)),
    ("levert for sent", (("tvangsmulkt", "forsinkelsesgebyr"),)),
    ("levering for sent", (("tvangsmulkt", "forsinkelsesgebyr"),)),
    ("betalte for sent", (("purregebyr", "forsinkelsesrente", "purring"),)),
    ("betalt for sent", (("purregebyr", "forsinkelsesrente", "purring"),)),
)

# Multi-word English phrases checked on word boundaries BEFORE single-token
# expansion. Words consumed by a matched phrase are not re-expanded as single
# tokens, preventing e.g. «reverse charge VAT» from firing «reverse» -> voucher
# reversal.
_ENGLISH_PHRASE_SYNONYMS: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    ("reverse charge", (("omvendt",), ("avgiftsplikt",))),
    ("cross border", (("utland", "utenlandsk"), ("valuta",))),
    ("cross-border", (("utland", "utenlandsk"), ("valuta",))),
    ("united kingdom", (("storbritannia", "uk", "utland"),)),
    ("great britain", (("storbritannia", "uk", "utland"),)),
    ("foreign exchange", (("valuta", "valutagevinst", "valutatap"),)),
    ("exchange rate", (("valutakurs", "valuta"),)),
    ("home office", (("hjemmekontor",),)),
    ("credit note", (("kreditnota",),)),
    ("bank fee", (("bankgebyr",),)),
    ("bank fees", (("bankgebyr",),)),
    ("vat return", (("mva",), ("melding",))),
    ("tax return", (("skattemelding",),)),
    ("annual accounts", (("årsregnskap",),)),
    ("shareholder register", (("aksjonærregisteroppgaven",),)),
    ("shareholder loan", (("aksjonærlån", "utbytte"),)),
    ("fixed asset", (("driftsmiddel",),)),
    ("fixed assets", (("driftsmiddel",),)),
    ("bad debt", (("tap",), ("fordring",))),
    ("opening balance", (("inngående",), ("balanse",))),
    ("year end", (("årsavslutning",),)),
    ("year-end", (("årsavslutning",),)),
    ("overtime meal", (("overtidsmat",),)),
    ("overtime food", (("overtidsmat",),)),
    ("holiday pay", (("feriepenger",),)),
    ("per diem", (("diett",),)),
    ("cash flow", (("likviditet",),)),
    ("chart of accounts", (("kontoplan",),)),
    ("import vat", (("innførselsmva", "vareimport"),)),
    ("withholding tax", (("forskuddstrekk",),)),
    ("employer contribution", (("arbeidsgiveravgift",),)),
    ("bank reconciliation", (("bankavstemming",),)),
    ("split payment", (("sammensatt", "splitt"),)),
    ("compound voucher", (("sammensatt",), ("bilag",))),
    ("mixed vat", (("sammensatt", "blandet"), ("mva",))),
    ("customs fee", (("utleggsgebyr", "vareimport", "toll"),)),
    ("import fee", (("utleggsgebyr", "vareimport", "toll"),)),
    ("sick pay", (("sykepenger", "arbeidsgiverperiode", "1579"),)),
    ("sick leave", (("sykepenger", "sykefravær", "arbeidsgiverperiode"),)),
    ("employer period", (("arbeidsgiverperiode", "sykepenger"),)),
    ("late fee", (("forsinkelsesgebyr", "tvangsmulkt"),)),
    ("late filing", (("forsinkelsesgebyr", "tvangsmulkt"),)),
    ("coercive fine", (("tvangsmulkt", "forsinkelsesgebyr"),)),
    ("delete voucher", (("slette", "reversere"), ("bilag",))),
    ("reverse voucher", (("reversere", "reversering"), ("bilag",))),
    ("fix mistake", (("rette", "feil", "reversere"),)),
    ("take money out", (("uttak", "privatuttak", "utbytte", "lønn"),)),
    ("withdraw money", (("uttak", "privatuttak", "utbytte", "lønn"),)),
    ("owner withdrawal", (("privatuttak", "uttak", "utbytte"),)),
    ("reminder fee", (("purregebyr", "purring", "inkasso"),)),
    ("default interest", (("forsinkelsesrente", "morarente"),)),
)

# Single-word English accounting & cross-border terms -> Norwegian equivalents.
_ENGLISH_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    # Cross-border, countries, currencies, FX
    "uk": ("storbritannia", "utland", "utenlandsk"),
    "britain": ("storbritannia", "utland"),
    "british": ("storbritannia", "utland"),
    "china": ("kina", "vareimport", "innførselsmva"),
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
    "withdraw": ("uttak", "privatuttak", "utbytte"),
    "withdrawal": ("uttak", "privatuttak", "utbytte"),
    "drawings": ("privatuttak", "uttak", "2060"),
    "payroll": ("lønn", "melding"),
    "salary": ("lønn",),
    "wages": ("lønn",),
    "pension": ("otp", "pensjon"),
    "vacation": ("feriepenger",),
    "sick": ("sykepenger", "sykefravær", "arbeidsgiverperiode"),
    "sickness": ("sykepenger", "sykefravær", "arbeidsgiverperiode"),
    "illness": ("sykepenger", "sykefravær", "arbeidsgiverperiode"),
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
    "tool": ("verktøy", "utstyr", "6500"),
    "tools": ("verktøy", "utstyr", "6500"),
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
    "shareholder": ("aksjonær", "aksjonærregisteroppgaven", "aksjekapital"),
    "shareholders": ("aksjonær", "aksjonærregisteroppgaven", "aksjekapital"),
    "farming": ("landbruk",),
    "agriculture": ("landbruk",),
    # Splits, reversals, fines and reminders
    "split": ("splitt", "sammensatt"),
    "composite": ("sammensatt", "splitt"),
    "delete": ("slette", "reversere", "bilag"),
    "reverse": ("reversere", "reversering", "bilag"),
    "reversal": ("reversere", "reversering", "bilag"),
    "mistake": ("feil", "reversere", "bilag"),
    "error": ("feil", "reversere", "bilag"),
    "correct": ("rette", "korrigere", "reversere"),
    "correction": ("korrigering", "reversere", "bilag"),
    "fine": ("bot", "bøter", "tvangsmulkt", "7798"),
    "fines": ("bøter", "tvangsmulkt", "forsinkelsesgebyr", "7798"),
    "penalty": ("tvangsmulkt", "forsinkelsesgebyr"),
    "penalties": ("tvangsmulkt", "forsinkelsesgebyr"),
    "reminder": ("purring", "purregebyr"),
    "collection": ("inkasso", "inkassovarsel"),
    # Opening balances, multiple bank accounts, and associations (Norwegian + English)
    "startverdier": ("inngående", "balanse", "egenkapital"),
    "startverdi": ("inngående", "balanse", "egenkapital"),
    "startbalanse": ("inngående", "balanse", "egenkapital"),
    "startsaldo": ("inngående", "balanse", "egenkapital"),
    "startsaldoer": ("inngående", "balanse", "egenkapital"),
    "åpningsbalanse": ("inngående", "balanse", "egenkapital"),
    "sparekonto": ("bankinnskudd", "bankkonto", "1920"),
    "brukskonto": ("bankinnskudd", "bankkonto", "1920"),
    "driftskonto": ("bankinnskudd", "bankkonto", "1920"),
    "bankkontoer": ("bankinnskudd", "bankkonto", "1920"),
    "association": ("forening", "egenkapital", "2050"),
    "forening": ("egenkapital", "2050"),
    "stiftelse": ("egenkapital", "2050"),
    # Inflected Norwegian and English loan, repayment, and equipment terms
    "lånet": ("lån", "banklån", "2220", "8150"),
    "lånt": ("lån", "banklån", "2220", "8150"),
    "låne": ("lån", "banklån", "2220", "8150"),
    "låner": ("lån", "banklån", "2220", "8150"),
    "lånene": ("lån", "banklån", "2220", "8150"),
    "låneopptak": ("lån", "banklån", "2220", "8150"),
    "nedbetaling": ("avdrag", "lån", "2220", "8150"),
    "pantelån": ("lån", "banklån", "2220", "2240"),
    "kassekreditt": ("lån", "banklån", "2220", "2380"),
    "långiver": ("lån", "banklån", "2220", "2290"),
    "loans": ("lån", "banklån", "2220", "8150"),
    "borrowed": ("lån", "banklån", "2220", "8150"),
    "repayment": ("avdrag", "lån", "2220"),
    "instalment": ("avdrag", "lån", "2220"),
    "installment": ("avdrag", "lån", "2220"),
    "utstyret": ("utstyr", "driftsmiddel", "1250", "6500"),
}


def _match_phrase_span(phrase: str, query_words: list[str]) -> tuple[int, int] | None:
    """Return ``(start, end)`` word indices when ``phrase`` matches contiguously."""
    phrase_words = [w for w in _WORD_SPLIT_RE.split(phrase) if w]
    n = len(phrase_words)
    if n < 2 or len(query_words) < n:
        return None
    for idx in range(len(query_words) - n + 1):
        if query_words[idx : idx + n] == phrase_words:
            return idx, idx + n
    return None


def expand_query_token_groups(
    tokens: Sequence[str], normalized_query: str
) -> tuple[tuple[str, ...], ...]:
    """Build per-concept token groups combining raw tokens with phrase/EN synonyms.

    Multi-word Norwegian and English phrases are matched on word boundaries
    *before* grammatical stop words are removed, so beginner queries like
    «kan jeg ta ut penger fra selskapet» preserve the phrase meaning while
    dropping filler words. Each returned group represents one user search
    concept: the scorer takes the highest match among the group's variants.
    """
    if not tokens:
        return ()

    query_words = [w for w in _WORD_SPLIT_RE.split(normalized_query) if w]
    groups: list[tuple[str, ...]] = []
    seen_groups: set[tuple[str, ...]] = set()
    covered_indices: set[int] = set()

    def _add_group(group: tuple[str, ...]) -> None:
        deduped = tuple(dict.fromkeys(group))
        if deduped and deduped not in seen_groups:
            seen_groups.add(deduped)
            groups.append(deduped)

    # 1. Match multi-word phrases BEFORE stop-word stripping and single-token
    #    expansion so phrases containing stop words ("ta ut penger") or
    #    ambiguous words ("reverse charge") resolve to their exact concept.
    for phrase_table in (_NORWEGIAN_PHRASE_SYNONYMS, _ENGLISH_PHRASE_SYNONYMS):
        for phrase, mapped_groups in phrase_table:
            span = _match_phrase_span(phrase, query_words)
            if span is None:
                continue
            start, end = span
            if any(i in covered_indices for i in range(start, end)):
                continue
            covered_indices.update(range(start, end))
            for concept_group in mapped_groups:
                _add_group(concept_group)

    covered_words = {query_words[i] for i in covered_indices}
    remaining = [tok for tok in tokens if tok not in covered_words]

    # 2. Drop unambiguous grammatical stop words when substantive concepts exist.
    substantive = [tok for tok in remaining if tok not in _STOP_WORDS]
    active_tokens = substantive if (substantive or groups) else list(tokens)

    for tok in active_tokens:
        variants = (tok, *_ENGLISH_TOKEN_SYNONYMS.get(tok, ()))
        _add_group(variants)

    return tuple(groups)
