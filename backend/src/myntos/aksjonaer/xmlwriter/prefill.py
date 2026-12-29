"""Skatteetaten RF-1086 prefill and uploaded RF-1086 XML/ZIP document parsing."""

from __future__ import annotations

import io
import logging
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from xml.parsers import expat

from myntos.aksjonaer._bounds import (
    MAX_RF1086_INT,
    MAX_RF1086_TOTAL_DIGITS,
    require_db_money_decimal,
    require_db_per_share_decimal,
)
from myntos.aksjonaer.codes import (
    SHARE_CLASS_CODES,
    ShareholderKind,
    normalize_share_class_code,
    validate_foreign_id,
    validate_isin,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.xmlwriter.common import _ZERO
from myntos.core import xml_safe
from myntos.core.xml_safe import local_name as _local
from myntos.saft.reader import ZipMemberTooLargeError, read_zip_member_bounded

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrefillShareholder:
    share_class_code: str
    kind: str
    name: str
    national_id: str | None
    orgnr: str | None
    foreign_id: str | None
    address: str | None
    postal_code: str | None
    city: str | None
    country_code: str
    opening_shares: int


@dataclass(frozen=True)
class PrefillShareClass:
    code: str
    name: str
    isin: str | None
    opening_year: int
    opening_shares: int
    opening_par_value: Decimal
    opening_share_capital: Decimal
    opening_paid_in_capital: Decimal
    opening_paid_in_premium: Decimal


@dataclass(frozen=True)
class ParsedPrefill:
    share_classes: tuple[PrefillShareClass, ...]
    shareholders: tuple[PrefillShareholder, ...]


def _find_text(root: ET.Element, target_local: str) -> str | None:
    for elem in root.iter():
        if _local(elem.tag) == target_local and elem.text is not None:
            text = elem.text.strip()
            if text:
                return text
    return None


def _short_raw(raw: str, *, limit: int = 64) -> str:
    """Bound untrusted XML snippets echoed into validation errors."""
    if len(raw) <= limit:
        return repr(raw)
    return repr(raw[:limit] + "...")


def _find_decimal(root: ET.Element, target_local: str) -> Decimal:
    raw = _find_text(root, target_local)
    if raw is None:
        return _ZERO
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace("\u2212", "-").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation as err:
        raise InvalidAksjonaerDataError(
            f"Ugyldig tallverdi i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        ) from err
    if (
        not value.is_finite()
        or value.adjusted() >= MAX_RF1086_TOTAL_DIGITS
        or value.adjusted() < -MAX_RF1086_TOTAL_DIGITS
    ):
        raise InvalidAksjonaerDataError(
            f"Ugyldig tallverdi i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        )
    return value


def _find_int(root: ET.Element, target_local: str) -> int:
    raw = _find_text(root, target_local)
    if raw is None:
        return 0
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace("\u2212", "-").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation as err:
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        ) from err
    if (
        not value.is_finite()
        or value.adjusted() >= MAX_RF1086_TOTAL_DIGITS
        or value.adjusted() < -MAX_RF1086_TOTAL_DIGITS
    ):
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        )
    try:
        int_val = int(value)
    except (ValueError, OverflowError) as err:
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        ) from err
    if value != Decimal(int_val) or abs(int_val) > MAX_RF1086_INT:
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {_short_raw(raw)}."
        )
    return int_val


def _find_decimal_with_fallback(root: ET.Element, primary: str, fallback: str) -> Decimal:
    """Read ``primary`` if present (even when ``0``), falling back only when absent."""
    if _find_text(root, primary) is not None:
        return _find_decimal(root, primary)
    return _find_decimal(root, fallback)


def _find_int_with_fallback(root: ET.Element, primary: str, fallback: str) -> int:
    """Read ``primary`` if present (even when ``0``), falling back only when absent."""
    if _find_text(root, primary) is not None:
        return _find_int(root, primary)
    return _find_int(root, fallback)


def _normalise_class_code(raw: str | None) -> str:
    return normalize_share_class_code(raw)


def _clean_prefill_id(
    raw: str | None,
    *,
    expected_digits: int,
    label: str,
    strict: bool,
) -> str | None:
    if not raw:
        return None
    cleaned = "".join(raw.split())
    if not cleaned:
        return None
    if len(cleaned) != expected_digits or not cleaned.isascii() or not cleaned.isdigit():
        if strict:
            raise InvalidAksjonaerDataError(
                f"Ugyldig {label} i RF-1086-filen (forventet {expected_digits} siffer)."
            )
        return cleaned[:expected_digits]
    return cleaned


def _clean_prefill_foreign_id(raw: str | None, *, strict: bool) -> str | None:
    if not raw:
        return None
    cleaned = "".join(raw.split()).upper()
    if not cleaned:
        return None
    if strict:
        return validate_foreign_id(cleaned)
    return cleaned[:12]


def _clean_prefill_isin(raw: str | None, *, strict: bool) -> str | None:
    if not raw:
        return None
    cleaned = "".join(raw.split()).upper()
    if not cleaned:
        return None
    if strict:
        return validate_isin(cleaned)
    return cleaned[:35]


def _require_non_negative_opening(value: int | Decimal, label: str) -> None:
    if value < 0:
        raise InvalidAksjonaerDataError(
            f"Inngående {label} i RF-1086-filen kan ikke være negativt."
        )


_MAX_UPLOAD_XML_DOCS = 500
_MAX_PREFILL_SKJEMA_ROOTS = 5_000
_MAX_ZIP_ENTRIES = 5_000
_MAX_UPLOAD_UNPACKED_BYTES = 25 * 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024
_ORGNR_DIGITS_RE = re.compile(r"\D+")
_XML_ENCODING_RE = re.compile(
    rb'<\?xml[^>]*encoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']',
    re.IGNORECASE,
)


def _safe_filename(name: str | None, fallback: str = "arkiv.zip") -> str:
    cleaned = "".join(ch for ch in (name or "") if ord(ch) >= 0x20 and ord(ch) != 0x7F).strip()
    return cleaned[:120] or fallback


def _effective_limit(name: str, default: int) -> int:
    """Resolve upload cap from the package namespace so test monkeypatches apply."""
    pkg = sys.modules.get("myntos.aksjonaer.xmlwriter")
    if pkg is not None:
        val = getattr(pkg, name, default)
        if isinstance(val, int):
            return val
    return default


def _decode_xml_fallback(raw: bytes) -> str:
    """Decode raw XML bytes honoring any declared encoding (e.g. ISO-8859-1)."""
    match = _XML_ENCODING_RE.search(raw[:256])
    if match is not None:
        declared = match.group(1).decode("ascii", errors="ignore")
        try:
            return raw.decode(declared)
        except (LookupError, UnicodeDecodeError):
            pass
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _split_skjema_roots(xml_source: str | bytes) -> list[ET.Element]:
    """Parse one XML document or concatenated ``<Skjema>...</Skjema>`` fragments safely.

    Accepts raw ``bytes`` directly so Expat honors XML encoding declarations such as
    ``ISO-8859-1`` (common in Altinn/Skatteetaten RF-1086 files) without corrupting
    Norwegian characters (æ, ø, å).
    """
    if isinstance(xml_source, bytes):
        raw_bytes = xml_source
        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            raw_bytes = raw_bytes[3:]
        if not raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            raw_bytes = raw_bytes.strip(b" \t\r\n")
        if not raw_bytes:
            return []
        try:
            return [xml_safe.parse_xml_bytes(raw_bytes)]
        except xml_safe.DeclarationRefusedError as err:
            raise InvalidAksjonaerDataError(
                "Ugyldig XML-fil: DTD- og ENTITY-deklarasjoner er ikke tillatt."
            ) from err
        except (expat.ExpatError, ET.ParseError):
            # Some systems export concatenated RF-1086-U <Skjema> elements in one file.
            cleaned = _decode_xml_fallback(raw_bytes).lstrip("\ufeff").strip()
    else:
        cleaned = xml_source.lstrip("\ufeff").strip()
        if not cleaned:
            return []
        head, tail = cleaned[:256], cleaned[256:]
        head = re.sub(
            r'(<\?xml[^>?]{0,200}encoding\s*=\s*["\'])([^"\']{1,64})(["\'])',
            r"\g<1>UTF-8\g<3>",
            head,
            count=1,
            flags=re.IGNORECASE,
        )
        encoded_xml = (head + tail).encode("utf-8")
        try:
            return [xml_safe.parse_xml_bytes(encoded_xml)]
        except xml_safe.DeclarationRefusedError as err:
            raise InvalidAksjonaerDataError(
                "Ugyldig XML-fil: DTD- og ENTITY-deklarasjoner er ikke tillatt."
            ) from err
        except (expat.ExpatError, ET.ParseError):
            pass

    body = re.sub(r"<\?xml[^>?]{0,200}\?>", "", cleaned, flags=re.IGNORECASE).strip()
    if not body:
        return []
    try:
        wrapper = xml_safe.parse_xml_bytes(f"<Root>{body}</Root>".encode())
    except xml_safe.DeclarationRefusedError as err:
        raise InvalidAksjonaerDataError(
            "Ugyldig XML-fil: DTD- og ENTITY-deklarasjoner er ikke tillatt."
        ) from err
    except (expat.ExpatError, ET.ParseError) as err:
        raise InvalidAksjonaerDataError("Kunne ikke lese RF-1086 XML-filen.") from err
    return list(wrapper)


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining_bytes: int,
    archive_name: str,
) -> bytes:
    """Stream-read a ZIP member without trusting its header ``file_size``."""
    if info.flag_bits & 0x1:
        raise InvalidAksjonaerDataError(
            f"ZIP-arkivet «{archive_name}» inneholder passordbeskyttede filer."
        )
    if info.file_size > remaining_bytes:
        raise InvalidAksjonaerDataError("De opplastede filene er for store (maks 25 MB utpakket).")
    try:
        return read_zip_member_bounded(
            zf, info, max_bytes=remaining_bytes, chunk_size=_ZIP_CHUNK_BYTES
        )
    except ZipMemberTooLargeError as err:
        raise InvalidAksjonaerDataError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        ) from err
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
        raise InvalidAksjonaerDataError(
            f"Filen «{archive_name}» kunne ikke pakkes ut som et gyldig ZIP-arkiv."
        ) from err


def extract_xml_documents_from_uploads(
    uploads: Sequence[tuple[str, bytes]],
) -> list[tuple[str | None, bytes]]:
    """Unpack uploaded RF-1086 ``.xml`` and ``.zip`` files into ``(None, xml_bytes)`` pairs."""
    if not uploads:
        raise InvalidAksjonaerDataError("Velg minst én RF-1086 XML- eller ZIP-fil å importere.")

    max_xml_docs = _effective_limit("_MAX_UPLOAD_XML_DOCS", _MAX_UPLOAD_XML_DOCS)
    max_unpacked_bytes = _effective_limit("_MAX_UPLOAD_UNPACKED_BYTES", _MAX_UPLOAD_UNPACKED_BYTES)

    docs: list[tuple[str | None, bytes]] = []
    total_bytes = 0

    for filename, raw in uploads:
        safe_name = _safe_filename(filename, fallback="arkiv.zip")
        lower = safe_name.lower()
        if not raw:
            continue
        if lower.endswith(".zip") or raw[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    infolist = zf.infolist()
                    if len(infolist) > _MAX_ZIP_ENTRIES:
                        raise InvalidAksjonaerDataError(
                            f"ZIP-arkivet inneholder mer enn {_MAX_ZIP_ENTRIES} oppføringer."
                        )
                    for info in infolist:
                        if info.is_dir():
                            continue
                        member_name = info.filename
                        base = member_name.rsplit("/", 1)[-1]
                        if member_name.startswith("__MACOSX/") or base.startswith("."):
                            continue
                        if not base.lower().endswith(".xml"):
                            continue
                        if len(docs) >= max_xml_docs:
                            raise InvalidAksjonaerDataError(
                                f"ZIP-arkivet inneholder flere enn {max_xml_docs} XML-filer."
                            )
                        remaining = max_unpacked_bytes - total_bytes
                        member_bytes = _read_zip_member_bounded(
                            zf,
                            info,
                            remaining_bytes=remaining,
                            archive_name=safe_name,
                        )
                        total_bytes += len(member_bytes)
                        docs.append((None, member_bytes))
            except zipfile.BadZipFile as err:
                raise InvalidAksjonaerDataError(
                    f"Filen «{safe_name}» er ikke et gyldig ZIP-arkiv."
                ) from err
        else:
            if len(docs) >= max_xml_docs:
                raise InvalidAksjonaerDataError(
                    f"Kan høyst importere {max_xml_docs} XML-dokumenter om gangen."
                )
            total_bytes += len(raw)
            if total_bytes > max_unpacked_bytes:
                raise InvalidAksjonaerDataError("De opplastede filene er for store (maks 25 MB).")
            docs.append((None, raw))

    if not docs:
        raise InvalidAksjonaerDataError(
            "Fant ingen RF-1086 XML-filer i opplastingen. "
            "Last opp RF-1086 / RF-1086-U XML eller ZIP."
        )
    return docs


def parse_prefill_documents(
    documents: Sequence[tuple[str | None, str | bytes]],
    *,
    for_year: int,
    expected_orgnr: str | None = None,
    strict: bool = False,
) -> ParsedPrefill:
    """Parse ``(aksjeklasse, xml_string)`` pairs from Skatteetaten prefill or uploaded RF-1086 XML.

    Handles both shapes transparently:

    - **Skatteetaten prefill for ``for_year``** (``Inntektsar == for_year`` or absent):
      prior year's closing state sits in the ``Fjoraret`` fields.
    - **Filed prior-year RF-1086 / RF-1086-U** (``Inntektsar < for_year``):
      that year's closing state sits in the current-year fields (``datadef-29167``,
      ``datadef-17741``, etc.) and becomes the opening state for ``for_year - 1``
      (01.01 of ``for_year``).
    """
    classes: dict[str, PrefillShareClass] = {}
    holders: list[PrefillShareholder] = []
    holder_index_by_key: dict[tuple[str, ...], int] = {}
    expected_digits = _ORGNR_DIGITS_RE.sub("", expected_orgnr) if expected_orgnr else None
    max_roots = (
        _effective_limit("_MAX_UPLOAD_XML_DOCS", _MAX_UPLOAD_XML_DOCS)
        if strict
        else _MAX_PREFILL_SKJEMA_ROOTS
    )
    total_roots = 0

    for hinted_class, xml_text in documents:
        try:
            roots = _split_skjema_roots(xml_text)
        except InvalidAksjonaerDataError:
            if strict:
                raise
            logger.exception("Skatteetaten RF-1086 prefill XML could not be parsed")
            continue

        total_roots += len(roots)
        if total_roots > max_roots:
            raise InvalidAksjonaerDataError(
                f"Kan høyst importere {max_roots} XML-dokumenter om gangen."
            )

        for root in roots:
            blankett = (root.attrib.get("blankettnummer") or "").strip().upper()
            skjemanr = (root.attrib.get("skjemanummer") or "").strip()

            if expected_digits:
                doc_orgnr_raw = _find_text(root, "EnhetOrganisasjonsnummer-datadef-18")
                if doc_orgnr_raw:
                    doc_orgnr = _ORGNR_DIGITS_RE.sub("", doc_orgnr_raw)
                    if doc_orgnr != expected_digits:
                        shown_orgnr = doc_orgnr or _short_raw(doc_orgnr_raw, limit=32)
                        raise InvalidAksjonaerDataError(
                            f"RF-1086-filen tilhører organisasjonsnummer {shown_orgnr}, ikke "
                            f"dette selskapet ({expected_digits})."
                        )

            doc_year_raw = _find_text(root, "Inntektsar-datadef-692")
            doc_year = (
                int(doc_year_raw)
                if doc_year_raw
                and len(doc_year_raw) == 4
                and doc_year_raw.isascii()
                and doc_year_raw.isdigit()
                else None
            )
            use_closing_first = doc_year is not None and doc_year < for_year

            code = _normalise_class_code(
                hinted_class or _find_text(root, "AksjeType-datadef-17659")
            )

            if blankett == "RF-1086" or skjemanr == "890":
                if use_closing_first:
                    shares = _find_int_with_fallback(
                        root,
                        "AksjerMvAntall-datadef-29167",
                        "AksjerMvAntallFjoraret-datadef-29166",
                    )
                    par = _find_decimal_with_fallback(
                        root,
                        "AksjeMvPalydende-datadef-23945",
                        "AksjeMvPalydendeFjoraret-datadef-23944",
                    )
                    cap = _find_decimal_with_fallback(
                        root,
                        "AksjekapitalISINAksjetype-datadef-17664",
                        "AksjekapitalISINAksjetypeFjoraret-datadef-17663",
                    )
                    paid_in = _find_decimal_with_fallback(
                        root,
                        "AksjekapitalInnbetalt-datadef-5867",
                        "AksjekapitalInnbetaltFjoraret-datadef-8020",
                    )
                    premium = _find_decimal_with_fallback(
                        root,
                        "AksjeOverkursISINAksjetype-datadef-17661",
                        "AksjeOverkursISINAksjetypeFjoraret-datadef-17662",
                    )
                else:
                    shares = _find_int_with_fallback(
                        root,
                        "AksjerMvAntallFjoraret-datadef-29166",
                        "AksjerMvAntall-datadef-29167",
                    )
                    par = _find_decimal_with_fallback(
                        root,
                        "AksjeMvPalydendeFjoraret-datadef-23944",
                        "AksjeMvPalydende-datadef-23945",
                    )
                    cap = _find_decimal_with_fallback(
                        root,
                        "AksjekapitalISINAksjetypeFjoraret-datadef-17663",
                        "AksjekapitalISINAksjetype-datadef-17664",
                    )
                    paid_in = _find_decimal_with_fallback(
                        root,
                        "AksjekapitalInnbetaltFjoraret-datadef-8020",
                        "AksjekapitalInnbetalt-datadef-5867",
                    )
                    premium = _find_decimal_with_fallback(
                        root,
                        "AksjeOverkursISINAksjetypeFjoraret-datadef-17662",
                        "AksjeOverkursISINAksjetype-datadef-17661",
                    )
                _require_non_negative_opening(shares, "antall aksjer")
                _require_non_negative_opening(par, "pålydende")
                _require_non_negative_opening(cap, "aksjekapital")
                _require_non_negative_opening(premium, "overkurs")
                par = require_db_per_share_decimal(par, "inngående pålydende")
                cap = require_db_money_decimal(cap, "inngående aksjekapital")
                paid_in_label = "inngående innbetalt aksjekapital"
                paid_in = require_db_money_decimal(paid_in, paid_in_label, allow_negative=True)
                premium = require_db_money_decimal(premium, "inngående overkurs")
                isin = _clean_prefill_isin(
                    _find_text(root, "EnhetISINNummer-datadef-17513"), strict=strict
                )
                classes[code] = PrefillShareClass(
                    code=code,
                    name=SHARE_CLASS_CODES.get(code, f"Aksjeklasse {code}")[:80],
                    isin=isin,
                    opening_year=for_year - 1,
                    opening_shares=shares,
                    opening_par_value=par,
                    opening_share_capital=cap,
                    opening_paid_in_capital=paid_in,
                    opening_paid_in_premium=premium,
                )
            elif blankett == "RF-1086-U" or skjemanr == "923":
                fnr = _clean_prefill_id(
                    _find_text(root, "AksjonarFodselsnummer-datadef-1156"),
                    expected_digits=11,
                    label="fødselsnummer",
                    strict=strict,
                )
                orgnr = _clean_prefill_id(
                    _find_text(root, "AksjonarOrganisasjonsnummer-datadef-7597"),
                    expected_digits=9,
                    label="organisasjonsnummer",
                    strict=strict,
                )
                utl = _clean_prefill_foreign_id(
                    _find_text(root, "AksjonarUtenlandskIdenifikasjonsnummer-datadef-26626"),
                    strict=strict,
                )
                name = (
                    _find_text(root, "AksjonarNavn-datadef-1153")
                    or f"Aksjonær {orgnr or utl or 'ukjent'}"
                )[:150]
                postal_raw = _find_text(root, "AksjonarPostnummer-datadef-7598")
                postal = postal_raw[:15] if postal_raw else None
                city_raw = _find_text(root, "AksjonarPoststed-datadef-7599")
                city = city_raw[:35] if city_raw else None
                country_raw = (
                    (_find_text(root, "AksjonarLandkode-datadef-17740") or "NO").strip().upper()
                )
                if len(country_raw) != 2 or not country_raw.isascii() or not country_raw.isalpha():
                    if strict:
                        raise InvalidAksjonaerDataError(
                            "Ugyldig landkode i RF-1086-filen (forventet to bokstaver, f.eks. NO)."
                        )
                    country = "NO"
                else:
                    country = country_raw
                addr_parts = [
                    elem.text.strip()
                    for elem in root.iter()
                    if _local(elem.tag) == "AksjonarAdresse-datadef-1154"
                    and elem.text
                    and elem.text.strip()
                ]
                address = "\n".join(addr_parts)[:105] if addr_parts else None
                if fnr:
                    kind = ShareholderKind.PERSON.value
                    orgnr = None
                    utl = None
                elif orgnr:
                    kind = ShareholderKind.SELSKAP.value
                    utl = None
                else:
                    kind = ShareholderKind.UTENLANDSK.value
                if use_closing_first:
                    shares = _find_int_with_fallback(
                        root,
                        "AksjonarAksjerAntall-datadef-17741",
                        "AksjerAntallFjoraret-datadef-29168",
                    )
                else:
                    shares = _find_int_with_fallback(
                        root,
                        "AksjerAntallFjoraret-datadef-29168",
                        "AksjonarAksjerAntall-datadef-17741",
                    )
                _require_non_negative_opening(shares, "antall aksjer")
                if fnr:
                    holder_key: tuple[str, ...] = (code, "fnr", fnr)
                elif orgnr:
                    holder_key = (code, "orgnr", orgnr)
                elif utl:
                    holder_key = (code, "utl", utl)
                else:
                    holder_key = (code, "name", name.strip().casefold(), country)

                existing_idx = holder_index_by_key.get(holder_key)
                if existing_idx is not None:
                    if strict:
                        raise InvalidAksjonaerDataError(
                            f"RF-1086-filene inneholder flere underskjemaer for samme aksjonær "
                            f"(«{name}») i aksjeklasse {code}."
                        )
                    prev = holders[existing_idx]
                    combined_shares = prev.opening_shares + shares
                    if combined_shares > MAX_RF1086_INT:
                        raise InvalidAksjonaerDataError(
                            "Samlet inngående antall aksjer i RF-1086-filen overstiger "
                            "maksgrense på 15 siffer."
                        )
                    holders[existing_idx] = PrefillShareholder(
                        share_class_code=code,
                        kind=prev.kind,
                        name=prev.name,
                        national_id=prev.national_id,
                        orgnr=prev.orgnr,
                        foreign_id=prev.foreign_id,
                        address=prev.address or address,
                        postal_code=prev.postal_code or postal,
                        city=prev.city or city,
                        country_code=prev.country_code,
                        opening_shares=combined_shares,
                    )
                else:
                    holder_index_by_key[holder_key] = len(holders)
                    holders.append(
                        PrefillShareholder(
                            share_class_code=code,
                            kind=kind,
                            name=name,
                            national_id=fnr,
                            orgnr=orgnr,
                            foreign_id=utl,
                            address=address,
                            postal_code=postal,
                            city=city,
                            country_code=country,
                            opening_shares=shares,
                        )
                    )

    # If only Underskjema XMLs were uploaded without a matching Hovedskjema,
    # synthesize the share class from summed shareholder opening holdings.
    shares_by_class: dict[str, int] = {}
    for h in holders:
        shares_by_class[h.share_class_code] = (
            shares_by_class.get(h.share_class_code, 0) + h.opening_shares
        )
    for code, total_shares in shares_by_class.items():
        if total_shares > MAX_RF1086_INT:
            raise InvalidAksjonaerDataError(
                "Samlet inngående antall aksjer i RF-1086-filen overstiger maksgrense på 15 siffer."
            )
        if code not in classes:
            classes[code] = PrefillShareClass(
                code=code,
                name=SHARE_CLASS_CODES.get(code, f"Aksjeklasse {code}"),
                isin=None,
                opening_year=for_year - 1,
                opening_shares=total_shares,
                opening_par_value=_ZERO,
                opening_share_capital=_ZERO,
                opening_paid_in_capital=_ZERO,
                opening_paid_in_premium=_ZERO,
            )

    return ParsedPrefill(
        share_classes=tuple(classes.values()),
        shareholders=tuple(holders),
    )
