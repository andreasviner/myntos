"""Text normalization, Norwegian folding, phrase matching and scoring for Kontohjelp.

Pure functions used by :mod:`myntos.domain.kontohjelp.service`. Keeps short
alphabetic tokens (< 4 characters) strictly on word boundaries so tokens like
``fra``, ``ut``, ``lan`` (from ``lån``), ``enk``, ``nav`` or ``bil`` never
falsely prefix- or substring-match unrelated words such as ``frakt``,
``utland``, ``landbruk``, ``enkle``, ``navn`` or ``bilag``.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from myntos.domain.kontohjelp.catalogue import GlossaryTerm, ScenarioEntry

_NON_WORD_RE = re.compile(r"[\W_]+")
_WORD_TOKEN_RE = re.compile(r"[^\W_]+")
_SPACED_THOUSANDS_RE = re.compile(r"(?<=\d) (?=\d{3}\b)")
_PRESERVE_NORDIC = frozenset("æøåÆØÅ")
_ACCENT_FOLD_BLOCKED = frozenset({"alle", "arme", "entre", "foret"})

# Minimum character length for an alphabetic token (and its folded form) to
# qualify for prefix or substring matching. Shorter alphabetic tokens must match
# on whole-word boundaries so "lan"/"fra"/"ut"/"uk"/"enk"/"nav"/"bil"/"mat"
# never cause false hits on "landbruk", "frakt", "utland", "uker", "enkle",
# "navn", "bilag" or "automatisk".
_MIN_PREFIX_SUBSTRING_LEN = 4


def _strip_non_nordic_accents(text: str) -> str:
    """Fold non-Nordic diacritics (ô->o, é->e, ö->o) on 4+ char words safely."""
    composed = unicodedata.normalize("NFC", text)
    if composed.isascii():
        return composed

    def _fold_word(match: re.Match[str]) -> str:
        word = match.group(0)
        if len(word) < _MIN_PREFIX_SUBSTRING_LEN:
            return word
        out: list[str] = []
        for ch in word:
            if ch in _PRESERVE_NORDIC or ord(ch) < 128:
                out.append(ch)
                continue
            decomposed = unicodedata.normalize("NFKD", ch)
            out.append("".join(c for c in decomposed if not unicodedata.combining(c)))
        folded = "".join(out)
        if folded in _ACCENT_FOLD_BLOCKED:
            return word
        return folded

    return _WORD_TOKEN_RE.sub(_fold_word, composed)


def _fold_norwegian_digraph(text: str) -> str:
    """Transliterate æ/ø/å to ae/oe/aa so ASCII queries match Norwegian words."""
    return text.replace("æ", "ae").replace("ø", "oe").replace("å", "aa")


def _fold_norwegian_simple(text: str) -> str:
    """Fold æ/ø/å to a/o/a and safe 4+ char diacritics so 'lonn' and 'kraftfor' match."""
    return _strip_non_nordic_accents(text).replace("æ", "a").replace("ø", "o").replace("å", "a")


def _normalize_text(text: str) -> str:
    """Lowercase and collapse spacing inside Norwegian thousand-separated numbers."""
    lowered = " ".join(unicodedata.normalize("NFKC", text).lower().split())
    return _SPACED_THOUSANDS_RE.sub("", lowered)


def tokenize_norwegian(text: str) -> tuple[str, ...]:
    """Split ``text`` into lowercase Norwegian tokens, preserving æ/ø/å and digits."""
    normalized = _normalize_text(text)
    if not normalized:
        return ()
    return tuple(tok for tok in _NON_WORD_RE.split(normalized) if tok)


def _token_variants(token: str) -> tuple[str, ...]:
    """All folded representations of one token, deduplicated in priority order."""
    variants = [token, _fold_norwegian_digraph(token), _fold_norwegian_simple(token)]
    # Reverse digraphs too so querying "loenn" or "aarsavslutning" matches "lønn" / "årsavslutning".
    simplified = token.replace("ae", "a").replace("oe", "o").replace("aa", "a")
    variants.append(simplified)
    seen: list[str] = []
    for item in variants:
        if item and item not in seen:
            seen.append(item)
    return tuple(seen)


def _field_forms(text: str) -> tuple[str, str, str]:
    """Precompute exact, digraph-folded and simple-folded forms of a searchable field."""
    base = _normalize_text(text)
    return base, _fold_norwegian_digraph(base), _fold_norwegian_simple(base)


def _phrase_in_words(phrase: str, text_words: list[str]) -> bool:
    """Return True when a multi-word ``phrase`` appears contiguously in ``text_words``."""
    phrase_words = [w for w in _NON_WORD_RE.split(phrase) if w]
    n = len(phrase_words)
    if n < 2 or len(text_words) < n:
        return False
    return any(text_words[idx : idx + n] == phrase_words for idx in range(len(text_words) - n + 1))


def _match_token_in_forms(token: str, forms: tuple[str, str, str]) -> int:
    """Return the highest weighted match score for ``token`` against field forms.

    Exact field hit (100) > whole-word hit (75) > word prefix hit (55) >
    substring hit (30). Alphabetic tokens shorter than 4 characters (or whose
    folded variant is shorter than 4 characters) only match on whole-word
    boundaries so short words never collide with unrelated longer words.
    """
    raw, digraph, simple = forms
    haystacks = (raw, digraph, simple)
    token_allows_partial = token.isdigit() or len(token) >= _MIN_PREFIX_SUBSTRING_LEN
    best = 0
    for candidate in _token_variants(token):
        allow_prefix = candidate.isdigit() or (
            token_allows_partial and len(candidate) >= _MIN_PREFIX_SUBSTRING_LEN
        )
        allow_substring = (
            not candidate.isdigit()
            and token_allows_partial
            and len(candidate) >= _MIN_PREFIX_SUBSTRING_LEN
        )
        for haystack in haystacks:
            if not haystack:
                continue
            if candidate == haystack:
                return 100
            words = [w for w in _NON_WORD_RE.split(haystack) if w]
            if candidate in words:
                best = max(best, 75)
                continue
            if allow_prefix and any(w.startswith(candidate) for w in words):
                best = max(best, 55)
                continue
            if allow_substring and candidate in haystack:
                best = max(best, 30)
    return best


def _score_scenario(
    entry: ScenarioEntry,
    token_groups: tuple[tuple[str, ...], ...],
    raw_query: str,
    org_form: Literal["AS", "ENK"] | None,
) -> int:
    title_forms = _field_forms(entry.title)
    summary_forms = _field_forms(entry.summary)
    vat_forms = _field_forms(entry.vat_rule)
    legal_forms = _field_forms(entry.legal_ref)
    keyword_forms = tuple(_field_forms(kw) for kw in entry.keywords)

    total = 0
    matched_groups = 0

    # Phrase boosts run against the original normalized query BEFORE stop-word
    # stripping, so both short phrases ("programvare utland") and full beginner
    # sentences ("kan jeg ta ut penger fra selskapet", "gjorde en feil kan jeg
    # slette bilag") match multi-word keywords and titles cleanly.
    norm_query = _normalize_text(raw_query)
    if norm_query:
        query_forms = (
            norm_query,
            _fold_norwegian_digraph(norm_query),
            _fold_norwegian_simple(norm_query),
        )
        query_word_lists = tuple([w for w in _NON_WORD_RE.split(qf) if w] for qf in query_forms)
        if len(query_word_lists[0]) >= 2:
            phrase_boost = 0
            for qv, q_words in zip(query_forms, query_word_lists, strict=True):
                if qv in title_forms[0] or qv in title_forms[1] or qv in title_forms[2]:
                    phrase_boost = max(phrase_boost, 120)
                    break
                if any(qv in kf[0] or qv in kf[1] or qv in kf[2] for kf in keyword_forms):
                    phrase_boost = max(phrase_boost, 100)
                if any(
                    _phrase_in_words(kf_form, q_words) for kf in keyword_forms for kf_form in kf
                ):
                    phrase_boost = max(phrase_boost, 110)
            total += phrase_boost

    for group in token_groups:
        best = 0
        for tok in group:
            if tok == entry.recommended_account:
                best = max(best, 220)
            elif tok in entry.alternative_accounts:
                best = max(best, 150)
            elif tok.isdigit() and len(tok) in {2, 3}:
                if entry.recommended_account.startswith(tok):
                    best = max(best, 110)
                elif any(alt.startswith(tok) for alt in entry.alternative_accounts):
                    best = max(best, 80)

            t_score = _match_token_in_forms(tok, title_forms)
            if t_score:
                best = max(best, int(t_score * 1.6))

            for kf in keyword_forms:
                kw_score = _match_token_in_forms(tok, kf)
                if kw_score:
                    best = max(best, int(kw_score * 1.4))

            s_score = _match_token_in_forms(tok, summary_forms)
            if s_score:
                best = max(best, int(s_score * 0.7))

            v_score = _match_token_in_forms(tok, vat_forms)
            if v_score:
                best = max(best, int(v_score * 0.6))

            l_score = _match_token_in_forms(tok, legal_forms)
            if l_score:
                best = max(best, int(l_score * 0.5))

        if best > 0:
            matched_groups += 1
            total += best

    if matched_groups == 0 and total == 0:
        return 0

    # Reward matching all query concepts so multi-word queries rank exact hits at the top.
    if matched_groups == len(token_groups) and len(token_groups) > 1:
        total += 80

    if org_form is not None and entry.applies_to == org_form:
        total += 25

    return total


def _score_account(
    number: str,
    description: str,
    account_type: str,
    token_groups: tuple[tuple[str, ...], ...],
) -> int:
    desc_forms = _field_forms(description)
    type_forms = _field_forms(account_type)
    total = 0
    matched = 0
    for group in token_groups:
        best = 0
        for tok in group:
            if tok == number:
                best = max(best, 260)
            elif tok.isdigit() and number.startswith(tok):
                best = max(best, 140 + len(tok) * 20)
            d_score = _match_token_in_forms(tok, desc_forms)
            if d_score:
                best = max(best, int(d_score * 1.4))
            t_score = _match_token_in_forms(tok, type_forms)
            if t_score:
                best = max(best, int(t_score * 0.5))
        if best > 0:
            matched += 1
            total += best
    if matched == 0:
        return 0
    if matched == len(token_groups) and len(token_groups) > 1:
        total += 60
    return total


def _score_glossary(term: GlossaryTerm, token_groups: tuple[tuple[str, ...], ...]) -> int:
    term_forms = _field_forms(term.term)
    def_forms = _field_forms(term.short_definition)
    ex_forms = _field_forms(term.example)
    total = 0
    matched = 0
    for group in token_groups:
        best = 0
        for tok in group:
            t_score = _match_token_in_forms(tok, term_forms)
            if t_score:
                best = max(best, int(t_score * 1.7))
            d_score = _match_token_in_forms(tok, def_forms)
            if d_score:
                best = max(best, int(d_score * 0.9))
            e_score = _match_token_in_forms(tok, ex_forms)
            if e_score:
                best = max(best, int(e_score * 0.6))
        if best > 0:
            matched += 1
            total += best
    if matched == 0:
        return 0
    if matched == len(token_groups) and len(token_groups) > 1:
        total += 60
    return total
