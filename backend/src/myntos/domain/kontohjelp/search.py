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
from dataclasses import dataclass
from functools import lru_cache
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


@dataclass(frozen=True)
class _PreparedField:
    """Pre-normalized and pre-tokenized forms of a searchable text field."""

    forms: tuple[str, str, str]
    words: tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]
    # Deduplicated ``(haystack, words, word_set)`` entries for fast matching:
    # ASCII fields have identical raw/digraph/simple forms so scanning once is exact.
    unique_forms: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...]


@dataclass(frozen=True)
class _PreparedScenario:
    title: _PreparedField
    summary: _PreparedField
    vat_rule: _PreparedField
    legal_ref: _PreparedField
    keywords: tuple[_PreparedField, ...]
    keyword_phrases: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class _PreparedGlossary:
    term: _PreparedField
    short_definition: _PreparedField
    example: _PreparedField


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


@lru_cache(maxsize=4096)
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


def _build_prepared_field(text: str) -> _PreparedField:
    """Compute normalized forms and word splits without polluting the static cache."""
    base = _normalize_text(text)
    digraph = _fold_norwegian_digraph(base)
    simple = _fold_norwegian_simple(base)
    forms = (base, digraph, simple)
    words = (
        tuple(w for w in _NON_WORD_RE.split(base) if w),
        tuple(w for w in _NON_WORD_RE.split(digraph) if w),
        tuple(w for w in _NON_WORD_RE.split(simple) if w),
    )
    unique: list[tuple[str, tuple[str, ...], frozenset[str]]] = []
    seen_haystacks: set[str] = set()
    for haystack, w_tuple in zip(forms, words, strict=True):
        if haystack and haystack not in seen_haystacks:
            seen_haystacks.add(haystack)
            unique.append((haystack, w_tuple, frozenset(w_tuple)))
    return _PreparedField(forms=forms, words=words, unique_forms=tuple(unique))


@lru_cache(maxsize=8192)
def _prepare_field(text: str) -> _PreparedField:
    """Compute and cache normalized forms and word splits for a static/account field."""
    return _build_prepared_field(text)


@lru_cache(maxsize=256)
def _prepare_scenario(entry: ScenarioEntry) -> _PreparedScenario:
    keywords = tuple(_prepare_field(kw) for kw in entry.keywords)
    keyword_phrases = tuple(words for kf in keywords for words in kf.words if len(words) >= 2)
    return _PreparedScenario(
        title=_prepare_field(entry.title),
        summary=_prepare_field(entry.summary),
        vat_rule=_prepare_field(entry.vat_rule),
        legal_ref=_prepare_field(entry.legal_ref),
        keywords=keywords,
        keyword_phrases=keyword_phrases,
    )


@lru_cache(maxsize=256)
def _prepare_glossary(term: GlossaryTerm) -> _PreparedGlossary:
    return _PreparedGlossary(
        term=_prepare_field(term.term),
        short_definition=_prepare_field(term.short_definition),
        example=_prepare_field(term.example),
    )


def _phrase_words_in_query(phrase_words: tuple[str, ...], text_words: tuple[str, ...]) -> bool:
    """Return True when a multi-word ``phrase_words`` appears contiguously in ``text_words``."""
    n = len(phrase_words)
    if n < 2 or len(text_words) < n:
        return False
    first = phrase_words[0]
    limit = len(text_words) - n + 1
    for idx in range(limit):
        if text_words[idx] == first and text_words[idx : idx + n] == phrase_words:
            return True
    return False


def _match_token_in_prepared(token: str, field: _PreparedField) -> int:
    """Return the highest weighted match score for ``token`` against a prepared field.

    Exact field hit (100) > whole-word hit (75) > word prefix hit (55) >
    substring hit (30). Alphabetic tokens shorter than 4 characters (or whose
    folded variant is shorter than 4 characters) only match on whole-word
    boundaries so short words never collide with unrelated longer words.
    """
    unique_forms = field.unique_forms
    if not unique_forms:
        return 0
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
        for haystack, words, word_set in unique_forms:
            # Fast C-level substring reject: equality, whole-word, prefix, and
            # substring matches all require ``candidate in haystack``.
            if candidate not in haystack:
                continue
            if candidate == haystack:
                return 100
            if best < 75 and candidate in word_set:
                best = 75
                continue
            if best < 55 and allow_prefix and any(w.startswith(candidate) for w in words):
                best = 55
                continue
            if best < 30 and allow_substring:
                best = 30
    return best


def _score_scenario(
    entry: ScenarioEntry,
    token_groups: tuple[tuple[str, ...], ...],
    raw_query: str,
    org_form: Literal["AS", "ENK"] | None,
    *,
    query_prepared: _PreparedField | None = None,
) -> int:
    prepared = _prepare_scenario(entry)
    title_forms = prepared.title.forms
    keyword_fields = prepared.keywords

    total = 0
    matched_groups = 0

    # Phrase boosts run against the original normalized query BEFORE stop-word
    # stripping, so both short phrases ("programvare utland") and full beginner
    # sentences ("kan jeg ta ut penger fra selskapet", "gjorde en feil kan jeg
    # slette bilag") match multi-word keywords and titles cleanly.
    q_prepared = query_prepared
    if q_prepared is None:
        norm_query = _normalize_text(raw_query)
        if norm_query:
            q_prepared = _build_prepared_field(norm_query)
    if q_prepared is not None and len(q_prepared.words[0]) >= 2:
        phrase_boost = 0
        for qv, q_words in zip(q_prepared.forms, q_prepared.words, strict=True):
            if qv in title_forms[0] or qv in title_forms[1] or qv in title_forms[2]:
                phrase_boost = max(phrase_boost, 120)
                break
            if phrase_boost < 100 and any(
                qv in kf.forms[0] or qv in kf.forms[1] or qv in kf.forms[2] for kf in keyword_fields
            ):
                phrase_boost = 100
            if phrase_boost < 110 and any(
                _phrase_words_in_query(phrase_words, q_words)
                for phrase_words in prepared.keyword_phrases
            ):
                phrase_boost = 110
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

            t_score = _match_token_in_prepared(tok, prepared.title)
            if t_score:
                best = max(best, int(t_score * 1.6))

            for kf in keyword_fields:
                kw_score = _match_token_in_prepared(tok, kf)
                if kw_score:
                    best = max(best, int(kw_score * 1.4))

            s_score = _match_token_in_prepared(tok, prepared.summary)
            if s_score:
                best = max(best, int(s_score * 0.7))

            v_score = _match_token_in_prepared(tok, prepared.vat_rule)
            if v_score:
                best = max(best, int(v_score * 0.6))

            l_score = _match_token_in_prepared(tok, prepared.legal_ref)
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
    desc_field = _prepare_field(description)
    type_field = _prepare_field(account_type)
    total = 0
    matched = 0
    for group in token_groups:
        best = 0
        for tok in group:
            if tok == number:
                best = max(best, 260)
            elif tok.isdigit() and number.startswith(tok):
                best = max(best, 140 + len(tok) * 20)
            d_score = _match_token_in_prepared(tok, desc_field)
            if d_score:
                best = max(best, int(d_score * 1.4))
            t_score = _match_token_in_prepared(tok, type_field)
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
    prepared = _prepare_glossary(term)
    total = 0
    matched = 0
    for group in token_groups:
        best = 0
        for tok in group:
            t_score = _match_token_in_prepared(tok, prepared.term)
            if t_score:
                best = max(best, int(t_score * 1.7))
            d_score = _match_token_in_prepared(tok, prepared.short_definition)
            if d_score:
                best = max(best, int(d_score * 0.9))
            e_score = _match_token_in_prepared(tok, prepared.example)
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
