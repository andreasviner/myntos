"""KID: the payment reference that reconciles a payment to its invoice.

A KID (kundeidentifikasjon) is the number a payer types into their bank
alongside the amount. It travels with the payment, comes back to the seller in
the bank's OCR file, and is what lets a received krone be matched to the invoice
it settles instead of to a name and a date. That is its whole job, and it is why
the number is not arbitrary.

**The structure is utstedelsesdato + fakturanummer + kontrollsiffer**, and
nothing else:

- The **issue date** (``YYYYMMDD``) keeps every KID at least ten digits long
  without leading zeros or long runs of zeros to miscount, and tells a reader
  when the invoice was issued.
- The **invoice number** identifies the document being settled, and through it
  the customer. A company has one unbroken series (bokføringsforskriften
  § 5-1-3), so the number is unique within the books and never reused, even if
  a company issues thousands of invoices on the same day.
- The **check digit** is what makes a mistyped KID get rejected at the keyboard
  rather than reconciled against somebody else's invoice.

**No customer number, and no leading zeros.** Until 2026-10-23 the KID was a
five-digit customer number and a six-digit invoice number, both zero-padded
(``000000000018``), which forced payers to count long strings of zeros. From
2026-10-23 to 2026-11-25 it was just the invoice number plus check digit
(``18``), which was shorter than expected on invoices. Prefixing the eight-digit
issue date (``YYYYMMDD``) before the unpadded invoice number keeps every KID at
least ten digits with no leading zeros to miscount, while leaving sixteen digits
for the invoice number inside Nets' 25-digit limit so high-volume companies
issuing many invoices in a single day never collide or run out of room. The
customer number still buys nothing the invoice number does not already give: a
partial payment, a number typed off an old reminder and one transfer for two
invoices all still carry *an* invoice's KID, and that invoice names its buyer. A
seller with a KID-avtale that fixes a different format types their own KID,
which is checked but never overridden.

So invoice 1 issued on 2026-11-25 has the KID ``2026112512``, invoice 42 has
``20261125429``, and invoice 1042 has ``2026112510428``. Every bank takes two to
twenty-five digits on the payer's side and validates the check digit there.

The invoice number is assigned by :func:`~myntos.domain.faktura.service.issue`
and by nothing else: a draft has none, deliberately, because numbering drafts is
how a series acquires gaps. So a KID cannot exist before issue either, and
:func:`for_document_number` is called from the same function that hands out the
number. What the form shows before that is a preview (:func:`preview_for_next`),
which is honest about being one.

**Reading one back is a lookup, not a parse.** The KID is stored on the issued
document (``payment_reference``), so an OCR-file importer finds the invoice by
matching the reference exactly. Nothing has to read numbers back out of it by
position, which is what the old fixed widths were for.

**Two check-digit schemes, and we validate against both.** Norwegian banks use
MOD10 (Luhn) or MOD11, agreed per customer in the KID-avtale. We *generate*
MOD10, which is the more common of the two, but :func:`is_valid` accepts either,
because the alternative is telling a user whose bank agreed MOD11 that the KID
they typed is wrong. A typo still fails both about four times in five, which is
what the check digit is for.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Literal

KidFormat = Literal["dato_faktura", "aar_faktura", "faktura", "unik"]
KidModulus = Literal["mod10", "mod11"]

DEFAULT_KID_FORMAT: KidFormat = "unik"
DEFAULT_KID_MODULUS: KidModulus = "mod10"
VALID_KID_FORMATS: frozenset[str] = frozenset({"dato_faktura", "aar_faktura", "faktura", "unik"})
VALID_KID_MODULI: frozenset[str] = frozenset({"mod10", "mod11"})

# Eight-digit issue date (YYYYMMDD) plus at least one invoice-number digit and
# one check digit: every dato_faktura KID is at least ten digits.
DATE_LENGTH = 8
MIN_LENGTH = DATE_LENGTH + 2
# Four-digit issue year (YYYY) plus at least one invoice-number digit and one
# check digit: every aar_faktura KID is at least six digits (fixed 10 digits
# fits up to 99,999 invoices per year).
YEAR_LENGTH = 4
MIN_YEAR_LENGTH = YEAR_LENGTH + 2
# Standard Norwegian bank / Nets OCR minimum KID length (3 data digits + check).
MIN_FIXED_LENGTH = 4
# Opaque non-pattern KIDs require at least 8 digits (7 payload digits = 9M space)
# to stay collision-free, and default to fixed 10 digits (900M space, Norway's
# most common OCR agreement length) so banks only need one fixed KID length.
MIN_OPAQUE_LENGTH = 8
DEFAULT_OPAQUE_LENGTH = 10

# Nets' limit for the field. Leaves sixteen digits for the invoice number beside
# the eight-digit date and check digit. That is unreachable with sequential numbering,
# but truncation in build() is cheaper than a rejected payment file.
MAX_LENGTH = 25

_DIGITS = re.compile(r"\d+", re.ASCII)
_TEST_PREFIX_RE = re.compile(r"^\s*TEST-", re.ASCII)
_PREFIX_BEFORE_YEAR = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}?(?=(?:19|20)\d{2}-\d+$)", re.ASCII)
_PREFIX_WITH_HYPHEN = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}-", re.ASCII)
_PREFIX_ALPHA = re.compile(r"^[A-Za-z]{1,8}(?=\d)", re.ASCII)


def _strip_alphanumeric_prefix(document_number: str, *, prefix: str = "") -> str:
    """Strip an optional leading ``TEST-`` and/or custom prefix like ``INV-``, ``INV``, or ``B2B1``.

    Uses the company's configured ``prefix`` first when supplied so digit-bearing
    non-hyphen prefixes (e.g. ``B2B1`` + ``0001``) never leak digits into KIDs.
    Fallback stripping stops before a 4-digit year (``(?:19|20)\\d{2}-\\d+$``) so
    non-hyphen yearly numbers such as ``INV2026-0001`` keep their year intact and
    cannot collide with ``INV2027-0001``.
    """
    core = _TEST_PREFIX_RE.sub("", document_number, count=1).strip()
    clean_prefix = prefix.strip()
    if clean_prefix and core.upper().startswith(clean_prefix.upper()):
        candidate = core[len(clean_prefix) :]
        if _DIGITS.search(candidate):
            return candidate
    if core and not (core[0].isascii() and core[0].isdigit()):
        for pattern in (_PREFIX_BEFORE_YEAR, _PREFIX_WITH_HYPHEN, _PREFIX_ALPHA):
            match = pattern.match(core)
            if match is not None:
                candidate = core[match.end() :]
                if _DIGITS.search(candidate):
                    return candidate
    return core or document_number


@dataclass(frozen=True)
class KidConfig:
    """Per-bank-account OCR/KID generation rules matching the bank's agreement."""

    kid_format: KidFormat = DEFAULT_KID_FORMAT
    kid_length: int | None = None
    modulus: KidModulus = DEFAULT_KID_MODULUS

    @property
    def effective_length(self) -> int | None:
        """Exact fixed length produced by this config, or ``None`` when variable."""
        if self.kid_format == "unik":
            return self.kid_length if self.kid_length is not None else DEFAULT_OPAQUE_LENGTH
        return self.kid_length


def validate_config(
    *,
    kid_format: str = DEFAULT_KID_FORMAT,
    kid_length: int | None = None,
    modulus: str = DEFAULT_KID_MODULUS,
) -> KidConfig:
    """Validate and normalise per-account OCR KID settings.

    Raises :class:`ValueError` with a clear Norwegian message if the format,
    modulus, or fixed digit length cannot produce valid Nets/bank KIDs.
    """
    fmt = kid_format.strip().lower()
    if fmt not in VALID_KID_FORMATS:
        raise ValueError(
            "ugyldig KID-format. Velg «dato_faktura» (dato + fakturanummer), "
            "«aar_faktura» (år + fakturanummer), «faktura» (kun fakturanummer) "
            "eller «unik» (unik KID uten mønster)"
        )
    mod = modulus.strip().lower()
    if mod not in VALID_KID_MODULI:
        raise ValueError("ugyldig kontrollsiffermetode for KID. Velg «mod10» eller «mod11»")
    if kid_length is not None:
        if isinstance(kid_length, bool) or not isinstance(kid_length, int):
            raise ValueError("KID-lengde må være et heltall mellom 4 og 25 siffer")
        if fmt == "dato_faktura":
            min_allowed = MIN_LENGTH
        elif fmt == "aar_faktura":
            min_allowed = MIN_YEAR_LENGTH
        elif fmt == "unik":
            min_allowed = MIN_OPAQUE_LENGTH
        else:
            min_allowed = MIN_FIXED_LENGTH
        if kid_length < min_allowed or kid_length > MAX_LENGTH:
            if fmt == "dato_faktura":
                raise ValueError(
                    f"KID-lengde for dato + fakturanummer må være mellom {MIN_LENGTH} og "
                    f"{MAX_LENGTH} siffer. Velg formatet «År + fakturanummer» eller "
                    "«Kun fakturanummer» for kortere KID"
                )
            if fmt == "aar_faktura":
                raise ValueError(
                    f"KID-lengde for år + fakturanummer må være mellom {MIN_YEAR_LENGTH} og "
                    f"{MAX_LENGTH} siffer. Velg formatet «Kun fakturanummer» for kortere KID"
                )
            if fmt == "unik":
                raise ValueError(
                    f"KID-lengde for unik KID uten mønster må være mellom {MIN_OPAQUE_LENGTH} og "
                    f"{MAX_LENGTH} siffer. Velg formatet «Kun fakturanummer» for kortere KID"
                )
            raise ValueError(f"KID-lengde må være mellom {MIN_FIXED_LENGTH} og {MAX_LENGTH} siffer")
    return KidConfig(
        kid_format=fmt,  # type: ignore[arg-type]
        kid_length=kid_length,
        modulus=mod,  # type: ignore[arg-type]
    )


def config_from_bank_account(account: object | None) -> KidConfig:
    """Read a validated :class:`KidConfig` from a bank account row (or defaults)."""
    if account is None:
        return KidConfig()
    raw_format = getattr(account, "ocr_kid_format", None) or DEFAULT_KID_FORMAT
    raw_length = getattr(account, "ocr_kid_length", None)
    raw_modulus = getattr(account, "ocr_kid_modulus", None) or DEFAULT_KID_MODULUS
    try:
        return validate_config(
            kid_format=str(raw_format),
            kid_length=int(raw_length) if raw_length is not None else None,
            modulus=str(raw_modulus),
        )
    except ValueError:
        return KidConfig()


def _digits_of(value: str) -> str:
    """Only the digits in ``value``. A KID is digits and nothing else."""
    return "".join(_DIGITS.findall(value))


def mod10_check_digit(base: str) -> str:
    """The Luhn check digit for ``base``.

    Weights alternate 2, 1, 2, 1 … from the **right**, and a product above nine
    has its digits added rather than being used as it is; that is what makes the
    scheme catch a transposed pair as well as a single mistyped digit.
    """
    total = 0
    for position, character in enumerate(reversed(base)):
        product = int(character) * (2 if position % 2 == 0 else 1)
        total += product - 9 if product > 9 else product
    return str((10 - total % 10) % 10)


def mod11_check_digit(base: str) -> str | None:
    """The MOD11 check digit for ``base``, or ``None`` where none exists.

    Weights run 2, 3, 4, 5, 6, 7 from the right and repeat. A remainder of one
    would require a check digit of ten, which does not fit in a digit; the
    convention is that such a base cannot carry a MOD11 KID at all, so the answer
    is ``None`` rather than a wrong digit.
    """
    total = 0
    for position, character in enumerate(reversed(base)):
        total += int(character) * (position % 6 + 2)
    remainder = total % 11
    if remainder == 0:
        return "0"
    if remainder == 1:
        return None
    return str(11 - remainder)


def _complete_mod11(
    base: str,
    *,
    fixed_length: int | None,
    prefix_len: int,
) -> str:
    """Append a valid single-digit MOD11 check digit, avoiding remainder-1 bases.

    Roughly 1 in 11 numeric bases has MOD11 remainder 1 (no single digit 0-9).
    Modern Norwegian bank / PSD2 rails refuse ``-`` in KID references, so when a
    generated base hits remainder 1 we deterministically adjust a non-semantic
    padding position while preserving fixed length when requested:

    - Fixed length: replace the leftmost padding ``0`` after ``prefix_len`` with
      ``9`` (highest digit, keeping the adjusted KID disjoint from sequential
      invoice numbers ``1..89,999``). If no padding zero exists, adjust from
      ``9`` downwards until valid.
    - Variable length with a date prefix: insert separator ``0``(s) right after
      ``prefix_len`` (shifting the date weights; disjoint from normal bases whose
      invoice number never starts with ``0``).
    - Variable length without prefix: prepend ``1`` (and ``0``s if needed) so the
      weighted sum shifts cleanly without touching the invoice digits.
    """
    check = mod11_check_digit(base)
    if check is not None:
        return base + check

    if fixed_length is not None:
        tail = base[prefix_len:]
        if tail.startswith("0"):
            cand = base[:prefix_len] + "9" + tail[1:]
            check = mod11_check_digit(cand)
            if check is not None:
                return cand + check
        # Fallback when all digits in tail are already occupied.
        for pos in range(prefix_len, len(base)):
            for replacement in "9876543210":
                if replacement == base[pos]:
                    continue
                cand = base[:pos] + replacement + base[pos + 1 :]
                check = mod11_check_digit(cand)
                if check is not None:
                    return cand + check
        for replacement in "9876543210":
            if replacement == base[0]:
                continue
            cand = replacement + base[1:]
            check = mod11_check_digit(cand)
            if check is not None:
                return cand + check
    elif prefix_len > 0:
        prefix = base[:prefix_len]
        tail = base[prefix_len:]
        for sep_len in range(1, max(2, MAX_LENGTH - len(base))):
            cand = prefix + ("0" * sep_len) + tail
            if len(cand) >= MAX_LENGTH:
                break
            check = mod11_check_digit(cand)
            if check is not None:
                return cand + check
        for marker in "123456789":
            cand = prefix + "0" + marker + tail
            if len(cand) < MAX_LENGTH:
                check = mod11_check_digit(cand)
                if check is not None:
                    return cand + check
        # At MAX_LENGTH - 2..MAX_LENGTH - 1 where separator digits do not fit,
        # adjust a digit in tail (then prefix) so the result still carries a
        # genuine MOD11 check digit within Nets' 25-digit ceiling.
        for pos in range(prefix_len, len(base)):
            for replacement in "9876543210":
                if replacement == base[pos]:
                    continue
                cand = base[:pos] + replacement + base[pos + 1 :]
                check = mod11_check_digit(cand)
                if check is not None:
                    return cand + check
        for replacement in "9876543210":
            if replacement == base[0]:
                continue
            cand = replacement + base[1:]
            check = mod11_check_digit(cand)
            if check is not None:
                return cand + check
    else:
        # Normal variable-length faktura bases either have len == 3 (1..999)
        # or len >= 4 starting with 1..9, so prefixing "0" + marker (len >= 5,
        # starting with "0") is 100% disjoint from every normal invoice base
        # and guaranteed to shift the MOD11 remainder away from 1 on the
        # first marker ("1").
        for marker in "123456789":
            cand = "0" + marker + base
            if len(cand) < MAX_LENGTH:
                check = mod11_check_digit(cand)
                if check is not None:
                    return cand + check
        # At MAX_LENGTH - 1..MAX_LENGTH - 2: adjust leftmost digit.
        for replacement in "1234567890":
            if replacement == base[0]:
                continue
            cand = replacement + base[1:]
            check = mod11_check_digit(cand)
            if check is not None:
                return cand + check

    # Unreachable mathematically, kept so mypy sees a total return.
    return base + mod10_check_digit(base)


def _fnv1a_32(text: str) -> int:
    """32-bit FNV-1a hash used solely to seed deterministic preview samples.

    Mirrored identically in ``frontend/src/lib/kid.ts`` so preview examples in
    the browser match ``GET /faktura/neste-nummer`` without flicker. Never used
    for issued invoices, which draw from :func:`generate_opaque` via ``secrets``.
    """
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _preview_opaque_kid(
    document_number: str,
    *,
    issue_date: date,
    length: int,
    modulus: KidModulus,
) -> str:
    """Deterministic opaque sample KID for UI/API previews only."""
    payload_len = length - 1
    seed_prefix = f"{document_number}|{issue_date.strftime('%Y%m%d')}|{length}|{modulus}"
    base = "1" + ("0" * (payload_len - 1))
    for attempt in range(64):
        state = _fnv1a_32(f"{seed_prefix}|{attempt}")
        digits: list[str] = []
        for idx in range(payload_len):
            state = (state + 0x6D2B79F5) & 0xFFFFFFFF
            t = state
            t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
            t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
            val = (t ^ (t >> 14)) & 0xFFFFFFFF
            digits.append(str(1 + (val % 9)) if idx == 0 else str(val % 10))
        base = "".join(digits)
        if modulus == "mod11":
            check = mod11_check_digit(base)
            if check is not None:
                return base + check
        else:
            return base + mod10_check_digit(base)
    # Mathematically unreachable (~11^-64); fall back to MOD10 on last base.
    return base + mod10_check_digit(base)


def generate_opaque(
    *,
    length: int | None = None,
    modulus: KidModulus = DEFAULT_KID_MODULUS,
) -> str:
    """Generate a unique non-pattern opaque KID with a valid check digit.

    Norwegian banks and Mastercard Payment Services (Nets) validate only the
    configured digit length and check digit (MOD10 or MOD11) and never parse the
    payload digits. Using ``secrets`` prevents customers or third parties from
    inferring invoice volume or numbering sequence from the KID. The first digit
    is drawn from ``1..9`` so banks or spreadsheets never strip leading zeros.
    """
    cfg = validate_config(kid_format="unik", kid_length=length, modulus=modulus)
    target_len = cfg.effective_length or DEFAULT_OPAQUE_LENGTH
    return generate_random_kid(length=target_len, modulus=cfg.modulus)


def generate_random_kid(
    *,
    length: int,
    modulus: KidModulus = DEFAULT_KID_MODULUS,
) -> str:
    """Generate a random valid KID of exact ``length`` (4..25) under ``modulus``."""
    if not (MIN_FIXED_LENGTH <= length <= MAX_LENGTH):
        raise ValueError(f"KID-lengde må være mellom {MIN_FIXED_LENGTH} og {MAX_LENGTH} siffer")
    payload_len = length - 1
    while True:
        first = str(secrets.randbelow(9) + 1)
        rest = "".join(str(secrets.randbelow(10)) for _ in range(payload_len - 1))
        base = first + rest
        if modulus == "mod11":
            check = mod11_check_digit(base)
            if check is not None:
                return base + check
        else:
            return base + mod10_check_digit(base)


def build(
    document_number: str,
    *,
    issue_date: date,
    kid_format: KidFormat = DEFAULT_KID_FORMAT,
    kid_length: int | None = None,
    modulus: KidModulus = DEFAULT_KID_MODULUS,
    prefix: str = "",
) -> str:
    """Build a complete KID according to the chosen format, fixed/variable length, and modulus.

    Defaults (``dato_faktura``, variable length, ``mod10``) produce:
    issue date (``YYYYMMDD``) + unpadded invoice number + MOD10 check digit.

    When ``kid_length`` is set (e.g. ``10``, ``12``, ``15`` to match a fixed-length
    DNB/Nets OCR agreement), the invoice number is zero-padded so every generated
    KID has the exact configured digit length including its check digit.

    For ``unik`` (the default for new bank accounts), :func:`build` returns a
    deterministic preview sample of the configured fixed length (default 10
    digits); actual issued invoices use :func:`for_document_number` /
    :func:`generate_opaque` with ``secrets``.
    """
    cfg = validate_config(kid_format=kid_format, kid_length=kid_length, modulus=modulus)
    if cfg.kid_format == "unik":
        return _preview_opaque_kid(
            document_number,
            issue_date=issue_date,
            length=cfg.effective_length or DEFAULT_OPAQUE_LENGTH,
            modulus=cfg.modulus,
        )
    core_number = _strip_alphanumeric_prefix(document_number, prefix=prefix)
    number = _digits_of(core_number).lstrip("0") or "0"

    if cfg.kid_format == "dato_faktura":
        date_prefix = f"{issue_date.year:04d}{issue_date.month:02d}{issue_date.day:02d}"
        if cfg.kid_length is None:
            max_number_digits = MAX_LENGTH - 1 - len(date_prefix)
            base = date_prefix + number[-max_number_digits:]
        else:
            num_width = cfg.kid_length - 1 - len(date_prefix)
            base = date_prefix + number[-num_width:].rjust(num_width, "0")
        prefix_len = len(date_prefix)
    elif cfg.kid_format == "aar_faktura":
        year_prefix = f"{issue_date.year:04d}"
        # Avoid repeating the year when using yearly invoice numbers like
        # "2026-0001", "INV-2026-0001", "INV2026-0001", or unseparated
        # "20260001" / "F20260001" (year_separator="").
        year_sep_match = re.match(
            rf"^\s*(?:[A-Za-z][A-Za-z0-9]{{0,7}})?{re.escape(year_prefix)}\D+(\d+)\s*$",
            core_number,
            re.ASCII,
        )
        if year_sep_match is not None:
            year_number = year_sep_match.group(1).lstrip("0") or "0"
        else:
            stripped_core = core_number.strip()
            if (
                stripped_core.isascii()
                and stripped_core.isdigit()
                and len(stripped_core) >= 6
                and stripped_core.startswith(year_prefix)
            ):
                year_number = stripped_core[len(year_prefix) :].lstrip("0") or "0"
            else:
                year_number = number
        if cfg.kid_length is None:
            max_number_digits = MAX_LENGTH - 1 - len(year_prefix)
            base = year_prefix + year_number[-max_number_digits:]
        else:
            num_width = cfg.kid_length - 1 - len(year_prefix)
            base = year_prefix + year_number[-num_width:].rjust(num_width, "0")
        prefix_len = len(year_prefix)
    else:
        if cfg.kid_length is None:
            max_number_digits = MAX_LENGTH - 1
            trimmed = number[-max_number_digits:]
            base = trimmed.rjust(MIN_FIXED_LENGTH - 1, "0")
        else:
            num_width = cfg.kid_length - 1
            base = number[-num_width:].rjust(num_width, "0")
        prefix_len = 0

    if cfg.modulus == "mod11":
        return _complete_mod11(base, fixed_length=cfg.kid_length, prefix_len=prefix_len)
    return base + mod10_check_digit(base)


def is_valid_for_modulus(kid: str, modulus: KidModulus) -> bool:
    """Whether ``kid`` carries a valid check digit specifically under ``modulus``."""
    cleaned = kid.strip()
    if not (cleaned.isascii() and cleaned.isdigit()) or not 2 <= len(cleaned) <= MAX_LENGTH:
        return False
    base, check = cleaned[:-1], cleaned[-1]
    if modulus == "mod11":
        return check == mod11_check_digit(base)
    return check == mod10_check_digit(base)


def is_valid(kid: str) -> bool:
    """Whether ``kid`` carries a check digit that works under MOD10 **or** MOD11.

    Both, because which one applies is a matter of the seller's agreement with
    their bank and not something this system is told. A number that satisfies
    neither is a typo with about four-in-five confidence: enough to say
    something about, not enough to refuse an invoice over.
    """
    cleaned = kid.strip()
    if not (cleaned.isascii() and cleaned.isdigit()) or not 2 <= len(cleaned) <= MAX_LENGTH:
        return False
    base, check = cleaned[:-1], cleaned[-1]
    return check in (mod10_check_digit(base), mod11_check_digit(base))


def for_document_number(
    document_number: str,
    *,
    issue_date: date,
    config: KidConfig | None = None,
    prefix: str = "",
) -> str:
    """The KID an invoice numbered ``document_number`` issued on ``issue_date`` gets.

    Called at issue, from the same place the number and issue date are assigned.
    The buyer does not come into it: the invoice number already names them. When
    ``config.kid_format == "unik"``, draws a fresh opaque non-pattern KID of
    the configured fixed length (default 10 digits).
    """
    cfg = config or KidConfig()
    if cfg.kid_format == "unik":
        return generate_opaque(length=cfg.kid_length, modulus=cfg.modulus)
    return build(
        document_number,
        issue_date=issue_date,
        kid_format=cfg.kid_format,
        kid_length=cfg.kid_length,
        modulus=cfg.modulus,
        prefix=prefix,
    )


def preview_for_next(
    next_number: int | str,
    *,
    issue_date: date,
    config: KidConfig | None = None,
    prefix: str = "",
) -> str:
    """The KID the next invoice would get if issued on ``issue_date``.

    Accepts either a plain integer (``42``) or a formatted invoice number
    (``"2026-0001"``). A preview and not a reservation: nothing is taken from
    the series here, so an invoice issued in between, or waiting until another
    day to issue, moves this number on. That is why the interface labels it
    rather than presenting it as settled.
    """
    cfg = config or KidConfig()
    return build(
        str(next_number),
        issue_date=issue_date,
        kid_format=cfg.kid_format,
        kid_length=cfg.kid_length,
        modulus=cfg.modulus,
        prefix=prefix,
    )
