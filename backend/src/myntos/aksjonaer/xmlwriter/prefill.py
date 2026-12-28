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

from myntos.aksjonaer.codes import (
    SHARE_CLASS_CODES,
    ShareholderKind,
    normalize_share_class_code,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.xmlwriter.common import _ZERO
from myntos.core import xml_safe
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


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_text(root: ET.Element, target_local: str) -> str | None:
    for elem in root.iter():
        if _local(elem.tag) == target_local and elem.text is not None:
            text = elem.text.strip()
            if text:
                return text
    return None


def _find_decimal(root: ET.Element, target_local: str) -> Decimal:
    raw = _find_text(root, target_local)
    if raw is None:
        return _ZERO
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace("\u2212", "-").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation as err:
        raise InvalidAksjonaerDataError(
            f"Ugyldig tallverdi i RF-1086-feltet «{target_local}»: {raw!r}."
        ) from err
    if not value.is_finite() or abs(value.adjusted()) > 15:
        raise InvalidAksjonaerDataError(
            f"Ugyldig tallverdi i RF-1086-feltet «{target_local}»: {raw!r}."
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
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {raw!r}."
        ) from err
    if not value.is_finite() or abs(value.adjusted()) > 15:
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {raw!r}."
        )
    try:
        return int(value)
    except (ValueError, OverflowError) as err:
        raise InvalidAksjonaerDataError(
            f"Ugyldig heltall i RF-1086-feltet «{target_local}»: {raw!r}."
        ) from err


def _normalise_class_code(raw: str | None) -> str:
    return normalize_share_class_code(raw)


_MAX_UPLOAD_XML_DOCS = 500
_MAX_UPLOAD_UNPACKED_BYTES = 25 * 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024
_ORGNR_DIGITS_RE = re.compile(r"\D+")
_XML_ENCODING_RE = re.compile(
    rb'<\?xml[^>]*encoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']',
    re.IGNORECASE,
)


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
        lower = (filename or "").strip().lower()
        if not raw:
            continue
        if lower.endswith(".zip") or raw[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    for info in zf.infolist():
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
                            archive_name=filename or "arkiv.zip",
                        )
                        total_bytes += len(member_bytes)
                        docs.append((None, member_bytes))
            except zipfile.BadZipFile as err:
                raise InvalidAksjonaerDataError(
                    f"Filen «{filename}» er ikke et gyldig ZIP-arkiv."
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
    expected_digits = _ORGNR_DIGITS_RE.sub("", expected_orgnr) if expected_orgnr else None

    for hinted_class, xml_text in documents:
        try:
            roots = _split_skjema_roots(xml_text)
        except InvalidAksjonaerDataError:
            if strict:
                raise
            logger.exception("Skatteetaten RF-1086 prefill XML could not be parsed")
            continue

        for root in roots:
            blankett = (root.attrib.get("blankettnummer") or "").strip().upper()
            skjemanr = (root.attrib.get("skjemanummer") or "").strip()

            if expected_digits:
                doc_orgnr_raw = _find_text(root, "EnhetOrganisasjonsnummer-datadef-18")
                if doc_orgnr_raw:
                    doc_orgnr = _ORGNR_DIGITS_RE.sub("", doc_orgnr_raw)
                    if doc_orgnr and doc_orgnr != expected_digits:
                        raise InvalidAksjonaerDataError(
                            f"RF-1086-filen tilhører organisasjonsnummer {doc_orgnr}, ikke "
                            f"dette selskapet ({expected_digits})."
                        )

            doc_year_raw = _find_text(root, "Inntektsar-datadef-692")
            doc_year = int(doc_year_raw) if doc_year_raw and doc_year_raw.isdigit() else None
            use_closing_first = doc_year is not None and doc_year < for_year

            code = _normalise_class_code(
                hinted_class or _find_text(root, "AksjeType-datadef-17659")
            )

            if blankett == "RF-1086" or skjemanr == "890":
                if use_closing_first:
                    shares = _find_int(root, "AksjerMvAntall-datadef-29167") or _find_int(
                        root, "AksjerMvAntallFjoraret-datadef-29166"
                    )
                    par = _find_decimal(root, "AksjeMvPalydende-datadef-23945") or _find_decimal(
                        root, "AksjeMvPalydendeFjoraret-datadef-23944"
                    )
                    cap = _find_decimal(
                        root, "AksjekapitalISINAksjetype-datadef-17664"
                    ) or _find_decimal(root, "AksjekapitalISINAksjetypeFjoraret-datadef-17663")
                    paid_in = _find_decimal(
                        root, "AksjekapitalInnbetalt-datadef-5867"
                    ) or _find_decimal(root, "AksjekapitalInnbetaltFjoraret-datadef-8020")
                    premium = _find_decimal(
                        root, "AksjeOverkursISINAksjetype-datadef-17661"
                    ) or _find_decimal(root, "AksjeOverkursISINAksjetypeFjoraret-datadef-17662")
                else:
                    shares = _find_int(root, "AksjerMvAntallFjoraret-datadef-29166") or _find_int(
                        root, "AksjerMvAntall-datadef-29167"
                    )
                    par = _find_decimal(
                        root, "AksjeMvPalydendeFjoraret-datadef-23944"
                    ) or _find_decimal(root, "AksjeMvPalydende-datadef-23945")
                    cap = _find_decimal(
                        root, "AksjekapitalISINAksjetypeFjoraret-datadef-17663"
                    ) or _find_decimal(root, "AksjekapitalISINAksjetype-datadef-17664")
                    paid_in = _find_decimal(
                        root, "AksjekapitalInnbetaltFjoraret-datadef-8020"
                    ) or _find_decimal(root, "AksjekapitalInnbetalt-datadef-5867")
                    premium = _find_decimal(
                        root, "AksjeOverkursISINAksjetypeFjoraret-datadef-17662"
                    ) or _find_decimal(root, "AksjeOverkursISINAksjetype-datadef-17661")
                isin = _find_text(root, "EnhetISINNummer-datadef-17513")
                classes[code] = PrefillShareClass(
                    code=code,
                    name=SHARE_CLASS_CODES.get(code, f"Aksjeklasse {code}"),
                    isin=isin,
                    opening_year=for_year - 1,
                    opening_shares=shares,
                    opening_par_value=par,
                    opening_share_capital=cap,
                    opening_paid_in_capital=paid_in,
                    opening_paid_in_premium=premium,
                )
            elif blankett == "RF-1086-U" or skjemanr == "923":
                fnr = _find_text(root, "AksjonarFodselsnummer-datadef-1156")
                orgnr = _find_text(root, "AksjonarOrganisasjonsnummer-datadef-7597")
                utl = _find_text(root, "AksjonarUtenlandskIdenifikasjonsnummer-datadef-26626")
                name = _find_text(root, "AksjonarNavn-datadef-1153") or (
                    f"Aksjonær {orgnr or utl or 'ukjent'}"
                )
                postal = _find_text(root, "AksjonarPostnummer-datadef-7598")
                city = _find_text(root, "AksjonarPoststed-datadef-7599")
                country = (_find_text(root, "AksjonarLandkode-datadef-17740") or "NO").upper()[:2]
                addr_parts = [
                    elem.text.strip()
                    for elem in root.iter()
                    if _local(elem.tag) == "AksjonarAdresse-datadef-1154"
                    and elem.text
                    and elem.text.strip()
                ]
                if fnr:
                    kind = ShareholderKind.PERSON.value
                elif orgnr:
                    kind = ShareholderKind.SELSKAP.value
                else:
                    kind = ShareholderKind.UTENLANDSK.value
                if use_closing_first:
                    shares = _find_int(root, "AksjonarAksjerAntall-datadef-17741")
                    has_closing = _find_text(root, "AksjonarAksjerAntall-datadef-17741") is not None
                    if shares == 0 and not has_closing:
                        shares = _find_int(root, "AksjerAntallFjoraret-datadef-29168")
                else:
                    shares = _find_int(root, "AksjerAntallFjoraret-datadef-29168") or _find_int(
                        root, "AksjonarAksjerAntall-datadef-17741"
                    )
                holders.append(
                    PrefillShareholder(
                        share_class_code=code,
                        kind=kind,
                        name=name,
                        national_id=fnr,
                        orgnr=orgnr,
                        foreign_id=utl,
                        address="\n".join(addr_parts) if addr_parts else None,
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
