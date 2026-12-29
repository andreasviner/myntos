"""Import prior-year skattemelding and næringsspesifikasjon values into Myntos.

Pure, Decimal-only, XXE-safe parser accepting any XML document or ZIP archive
an auditor, accountant, or business owner downloads from Skatteetaten or an
earlier accounting system:

- Standalone ``naeringsspesifikasjon`` XML (any Skatteetaten version v4-v7)
- Standalone ``skattemeldingUpersonlig`` or ``skattemeldingPersonlig`` XML
- Skatteetaten API envelopes (``skattemeldingOgNaeringsspesifikasjonRequest``,
  ``skattemeldingOgNaeringsspesifikasjonResponse``, or ``skattemelding``
  containers holding base64 ``<dokument>`` entries)
- ZIP archives containing any combination of the above

Extracts every carry-forward figure needed for the new tax year:

- Tax-depreciation saldo closing balances per ``saldogruppe`` (a-j, c2)
- Gevinst- og tapskonto (GTK) closing balance
- Linearly depreciated and non-depreciable fixed assets
- ``midlertidigForskjell`` rows (shifting prior year's closing values into
  this year's ``ForrigeInntektsaar`` fields)
- ``fremfoertUnderskuddFraTidligereAar`` (from prior year's
  ``fremfoerbartUnderskuddIInntekt`` or ``samletUnderskudd``)
- Opening equity (``inngaaendeEgenkapital`` from prior year's closing equity)
- Optional ENK landbruk ``jordbrukskonto`` / ``skogOgToemmerkonto`` closing balances
"""

from __future__ import annotations

import base64
import io
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.parsers import expat

from myntos.core import xml_safe
from myntos.core.amount_parse import parse_optional_decimal_or_none as _parse_decimal
from myntos.core.i18n import is_english
from myntos.saft.reader import ZipMemberTooLargeError, read_zip_member_bounded
from myntos.skattemelding import codes
from myntos.skattemelding.errors import InvalidSkattemeldingImportError

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_HUNDRED = Decimal("100")
_MAX_UPLOAD_FILES = 200
_MAX_ZIP_ENTRIES = 10_000
_MAX_UNPACKED_BYTES = 25 * 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024

_VALID_SALDOGRUPPER = frozenset({"a", "b", "c", "c2", "d", "e", "f", "g", "h", "i", "j"})
_NEGATIVE_SALDO_CARRY = frozenset({"a", "c", "c2", "d", "j"})
_INDIVIDUAL_SALDO_GROUPS = frozenset({"e", "f", "g", "h", "i"})


@dataclass(frozen=True)
class ImportedSaldoOpening:
    """One saldogruppe opening balance carried forward from prior year."""

    saldogruppe: str
    label: str
    opening_value: Decimal
    rate_percent: Decimal | None = None


@dataclass(frozen=True)
class ImportedTempDiff:
    """One temporary difference row mapped for the target income year."""

    type: str
    regnskapsmessig: Decimal | None = None
    skattemessig: Decimal | None = None
    regnskapsmessig_forrige: Decimal | None = None
    skattemessig_forrige: Decimal | None = None
    beskrivelse: str | None = None


@dataclass(frozen=True)
class ImportedSkattemeldingPrior:
    """Complete set of prior-year carry-forward values extracted from XML/Skatteetaten."""

    source: str  # "xml_upload" | "skatteetaten_api" | "myntos_filing"
    source_year: int | None
    fremfoert_underskudd: Decimal | None = None
    inngaaende_egenkapital: Decimal | None = None
    midlertidige_forskjeller: tuple[ImportedTempDiff, ...] = ()
    saldi: tuple[ImportedSaldoOpening, ...] = ()
    gevinst_og_tapskonto: Decimal | None = None
    jordbrukskonto_inngaaende: Decimal | None = None
    toemmerkonto_inngaaende: Decimal | None = None
    notes: list[str] = field(default_factory=list)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _digits(raw: str | None) -> str:
    return "".join(ch for ch in (raw or "") if ch.isascii() and ch.isdigit())


def _money(val: Decimal) -> Decimal:
    if not val.is_finite() or abs(val.adjusted()) > 15:
        raise InvalidSkattemeldingImportError(
            "XML-filen inneholder et beløp utenfor gyldig tallområde."
        )
    try:
        quantized = val.quantize(_CENT, rounding=ROUND_HALF_UP)
        return ZERO if quantized == 0 else quantized
    except InvalidOperation as err:
        raise InvalidSkattemeldingImportError(
            "XML-filen inneholder et ugyldig beløp som ikke kan avrundes."
        ) from err


def _parse_xml_safe(data: bytes, *, filename: str | None = None) -> ET.Element:
    """Parse XML bytes through Expat with all DTD/entity declarations refused."""
    try:
        return xml_safe.parse_xml_bytes(data)
    except xml_safe.DeclarationRefusedError as err:
        raise InvalidSkattemeldingImportError(
            "XML-filen inneholder DOCTYPE/ENTITY-deklarasjoner og kan ikke importeres."
        ) from err
    except (expat.ExpatError, ET.ParseError) as err:
        if filename is not None:
            raise InvalidSkattemeldingImportError(
                f"Kunne ikke lese XML-filen «{filename}»: {err}"
            ) from err
        raise


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining_bytes: int,
    archive_name: str,
) -> bytes:
    """Stream-read a ZIP member without trusting its header ``file_size``."""
    if info.flag_bits & 0x1:
        raise InvalidSkattemeldingImportError(
            f"ZIP-arkivet «{archive_name}» inneholder passordbeskyttede filer."
        )
    if info.file_size > remaining_bytes:
        raise InvalidSkattemeldingImportError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        )
    try:
        return read_zip_member_bounded(
            zf, info, max_bytes=remaining_bytes, chunk_size=_ZIP_CHUNK_BYTES
        )
    except ZipMemberTooLargeError as err:
        raise InvalidSkattemeldingImportError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        ) from err
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
        raise InvalidSkattemeldingImportError(
            f"Kunne ikke pakke ut «{info.filename}» fra ZIP-arkivet «{archive_name}»."
        ) from err


def _find_child(parent: ET.Element, name: str) -> ET.Element | None:
    for child in parent:
        if _local(child.tag) == name:
            return child
    return None


def _leaf_text(node: ET.Element | None) -> str | None:
    if node is None:
        return None
    if node.text and node.text.strip():
        return node.text.strip()
    for elem in node.iter():
        if elem is not node and elem.text and elem.text.strip():
            return elem.text.strip()
    return None


def _leaf_decimal(node: ET.Element | None) -> Decimal | None:
    if node is None:
        return None
    for elem in node.iter():
        if (
            _local(elem.tag)
            in (
                "beloep",
                "beloepSomHeltall",
                "prosent",
                "tall",
            )
            and elem.text
            and elem.text.strip()
        ):
            parsed = _parse_decimal(elem.text)
            if parsed is not None:
                return parsed
    return _parse_decimal(_leaf_text(node))


def _unpack_xml_uploads(uploads: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    if not uploads:
        raise InvalidSkattemeldingImportError("Velg minst én XML- eller ZIP-fil å importere.")

    out: list[tuple[str, bytes]] = []
    total_bytes = 0

    for filename, raw in uploads:
        lower = (filename or "").lower()
        if lower.endswith(".zip") or raw[:4] == b"PK\x03\x04":
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw))
            except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as err:
                raise InvalidSkattemeldingImportError(
                    f"Kunne ikke åpne ZIP-arkivet «{filename}»."
                ) from err
            with zf:
                infos = zf.infolist()
                if len(infos) > _MAX_ZIP_ENTRIES:
                    raise InvalidSkattemeldingImportError(
                        f"ZIP-arkivet inneholder mer enn {_MAX_ZIP_ENTRIES} oppføringer."
                    )
                for info in infos:
                    if info.is_dir():
                        continue
                    inner = info.filename.replace("\\", "/")
                    base = inner.rsplit("/", 1)[-1]
                    if base.startswith(".") or inner.startswith("__MACOSX/"):
                        continue
                    if not base.lower().endswith(".xml"):
                        continue
                    if len(out) >= _MAX_UPLOAD_FILES:
                        raise InvalidSkattemeldingImportError(
                            f"ZIP-arkivet inneholder mer enn {_MAX_UPLOAD_FILES} XML-filer."
                        )
                    remaining = _MAX_UNPACKED_BYTES - total_bytes
                    data = _read_zip_member_bounded(
                        zf,
                        info,
                        remaining_bytes=remaining,
                        archive_name=filename or "arkiv.zip",
                    )
                    total_bytes += len(data)
                    out.append((base, data))
        else:
            if len(out) >= _MAX_UPLOAD_FILES:
                raise InvalidSkattemeldingImportError(
                    f"For mange filer i samme import (maks {_MAX_UPLOAD_FILES})."
                )
            total_bytes += len(raw)
            if total_bytes > _MAX_UNPACKED_BYTES:
                raise InvalidSkattemeldingImportError(
                    "De opplastede filene er for store (maks 25 MB totalt)."
                )
            out.append((filename or "skattemelding.xml", raw))

    if not out:
        raise InvalidSkattemeldingImportError("Fant ingen XML-filer i opplastingen.")
    return out


def _unwrap_documents(root: ET.Element) -> list[ET.Element]:
    """Unwrap Skatteetaten envelopes holding base64 ``<dokument>`` / ``<content>`` payloads."""
    loc = _local(root.tag)
    if loc in ("naeringsspesifikasjon", "skattemelding", "skattemeldingUpersonlig"):
        return [root]

    docs: list[ET.Element] = []
    decoded_total = 0
    for elem in root.iter():
        content_node = _find_child(elem, "content")
        if content_node is None or not content_node.text:
            continue
        raw_b64 = content_node.text.strip()
        # Bound decoded payload size before allocating to prevent envelope amplification.
        if (len(raw_b64) * 3) // 4 > (_MAX_UNPACKED_BYTES - decoded_total) + 4:
            raise InvalidSkattemeldingImportError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        try:
            decoded = base64.b64decode(raw_b64, validate=False)
        except ValueError:
            continue
        decoded_total += len(decoded)
        if decoded_total > _MAX_UNPACKED_BYTES:
            raise InvalidSkattemeldingImportError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        if b"<" not in decoded:
            continue
        try:
            inner = _parse_xml_safe(decoded)
        except (expat.ExpatError, ET.ParseError):
            continue
        docs.append(inner)

    return docs or [root]


def _parse_year_text(txt: str | None) -> int | None:
    if not txt or len(txt) != 4 or not txt.isascii() or not txt.isdigit():
        return None
    parsed = int(txt)
    return parsed if 1900 <= parsed <= 2100 else None


def _extract_year(roots: list[ET.Element]) -> int | None:
    for root in roots:
        for child in root:
            if _local(child.tag) == "inntektsaar":
                parsed = _parse_year_text(_leaf_text(child))
                if parsed is not None:
                    return parsed
        for elem in root.iter():
            if _local(elem.tag) == "inntektsaar":
                parsed = _parse_year_text(_leaf_text(elem))
                if parsed is not None:
                    return parsed
    return None


def _extract_taxpayer_orgnrs(
    outer_roots: list[ET.Element], inner_roots: list[ET.Element]
) -> list[str]:
    """Extract 9-digit taxpayer orgnr(s) only from authoritative taxpayer-identity tags.

    Never scans arbitrary descendant ``<organisasjonsnummer>`` elements, because
    Skatteetaten's skattemelding and næringsspesifikasjon XSDs place third-party
    orgnrs there (banks, employers, share issuers, funds, subsidiaries,
    konsernbidrag counterparties). Taxpayer orgnr lives in
    ``<innsendingsinformasjon><tin>`` on request envelopes (before unwrapping)
    and ``<informasjonTilSkattelister><organisasjonsnummer>`` on ``beregnetSkatt``.
    """
    found: list[str] = []
    for root in outer_roots:
        info = _find_child(root, "innsendingsinformasjon")
        if info is not None:
            tin = _digits(_leaf_text(_find_child(info, "tin")))
            if len(tin) == 9 and tin not in found:
                found.append(tin)
    for root in inner_roots:
        if _local(root.tag) in ("beregnetSkatt", "beregnetSkattUpersonlig"):
            skattelister = _find_child(root, "informasjonTilSkattelister")
            if skattelister is not None:
                org = _digits(_leaf_text(_find_child(skattelister, "organisasjonsnummer")))
                if len(org) == 9 and org not in found:
                    found.append(org)
    return found


_NSP_COMPUTED_TAGS = frozenset(
    {
        "utgaaendeVerdi",
        "utgaaendeEgenkapital",
        "utgaaendeVerdiPaaJordbrukskonto",
        "utgaaendeVerdiPaaToemmerkonto",
    }
)


def _nsp_richness(root: ET.Element) -> tuple[int, int]:
    """Score a ``naeringsspesifikasjon`` root, preferring computed responses over input requests."""
    computed_count = sum(1 for elem in root.iter() if _local(elem.tag) in _NSP_COMPUTED_TAGS)
    total_elements = sum(1 for _ in root.iter())
    return computed_count, total_elements


def _deduplicate_nsp_roots(roots: list[ET.Element]) -> list[ET.Element]:
    """Keep one authoritative ``naeringsspesifikasjon`` per ``(inntektsaar, partsreferanse)``.

    Uploading both a request envelope and a validation/response envelope for the
    same year produces two ``naeringsspesifikasjon`` roots; summing both would
    double saldi/GTK and duplicate temporary-difference rows. Prefer the root
    carrying Skatteetaten's computed ``utgaaendeVerdi`` fields.
    """
    best_by_key: dict[tuple[str, str], tuple[int, tuple[int, int]]] = {}
    for idx, root in enumerate(roots):
        if _local(root.tag) != "naeringsspesifikasjon":
            continue
        yr = (_leaf_text(_find_child(root, "inntektsaar")) or "").strip()
        part = (_leaf_text(_find_child(root, "partsreferanse")) or "").strip()
        key = (yr, part)
        score = _nsp_richness(root)
        prev = best_by_key.get(key)
        if prev is None or score > prev[1]:
            best_by_key[key] = (idx, score)
    keep_nsp_indices = {idx for idx, _ in best_by_key.values()}
    return [
        root
        for idx, root in enumerate(roots)
        if _local(root.tag) != "naeringsspesifikasjon" or idx in keep_nsp_indices
    ]


def _first_leaf_decimal(elem: ET.Element, *names: str) -> Decimal | None:
    """Return the first non-None decimal across ``names``, preserving explicit zero."""
    for name in names:
        val = _leaf_decimal(_find_child(elem, name))
        if val is not None:
            return val
    return None


def _parse_saldo_closing(elem: ET.Element, *, use_opening: bool) -> ImportedSaldoOpening | None:
    grp = (_leaf_text(_find_child(elem, "saldogruppe")) or "").strip().lower()
    if grp not in _VALID_SALDOGRUPPER:
        return None
    label = (_leaf_text(_find_child(elem, "objektbeskrivelse")) or f"Saldogruppe {grp}").strip()
    rate = _leaf_decimal(_find_child(elem, "avskrivningssats"))
    opening = _leaf_decimal(_find_child(elem, "inngaaendeVerdi")) or ZERO

    if use_opening:
        return ImportedSaldoOpening(
            saldogruppe=grp,
            label=label[:200],
            opening_value=_money(opening),
            rate_percent=rate,
        )

    closing = _leaf_decimal(_find_child(elem, "utgaaendeVerdi"))
    if closing is None:
        # Input-only request XML (derived utgaaendeVerdi omitted): compute closing.
        to_gtk_gain = _leaf_decimal(_find_child(elem, "gevinstOverfoertTilGevinstOgTapskonto"))
        to_gtk_loss = _leaf_decimal(_find_child(elem, "tapOverfoertTilGevinstOgTapskonto"))
        if grp in _INDIVIDUAL_SALDO_GROUPS and (
            (to_gtk_gain is not None and to_gtk_gain != ZERO)
            or (to_gtk_loss is not None and to_gtk_loss != ZERO)
        ):
            # Per-asset e-i saldo disposed with gain/loss transferred to GTK has zero closing.
            closing = ZERO
        else:
            additions = _leaf_decimal(_find_child(elem, "nyanskaffelse")) or ZERO
            improvements = _leaf_decimal(_find_child(elem, "paakostning")) or ZERO
            grants = _leaf_decimal(_find_child(elem, "offentligTilskudd")) or ZERO
            disposals = _leaf_decimal(_find_child(elem, "vederlagVedRealisasjonOgUttak")) or ZERO
            basis = opening + additions + improvements - grants - disposals
            sats = rate if rate is not None else ZERO
            if basis > ZERO:
                dep = _money(basis * sats / _HUNDRED)
                closing = _money(basis - dep)
            elif basis < ZERO:
                if grp in _NEGATIVE_SALDO_CARRY:
                    inc = _money(abs(basis) * sats / _HUNDRED)
                    closing = _money(basis + inc)
                else:
                    closing = ZERO
            else:
                closing = ZERO

    return ImportedSaldoOpening(
        saldogruppe=grp,
        label=label[:200],
        opening_value=_money(closing),
        rate_percent=rate,
    )


def _parse_gtk_closing(elem: ET.Element, *, use_opening: bool) -> Decimal | None:
    opening = _leaf_decimal(_find_child(elem, "inngaaendeVerdi")) or ZERO
    if use_opening:
        return _money(opening)
    closing = _leaf_decimal(_find_child(elem, "utgaaendeVerdi"))
    if closing is not None:
        return _money(closing)
    gain = (
        _first_leaf_decimal(
            elem,
            "sumGevinstVedRealisasjonOgUttak",
            "gevinstVedRealisasjonOgUttak",
            "gevinstOverfoertTilGevinstOgTapskonto",
        )
        or ZERO
    )
    loss = (
        _first_leaf_decimal(
            elem,
            "sumTapVedRealisasjonOgUttak",
            "tapVedRealisasjonOgUttak",
            "tapOverfoertTilGevinstOgTapskonto",
        )
        or ZERO
    )
    basis = opening + gain - loss
    rate = _leaf_decimal(_find_child(elem, "satsForInntektsfoeringOgInntektsfradrag"))
    sats = rate if rate is not None else Decimal("20")
    adj = _money(basis * sats / _HUNDRED)
    return _money(basis - adj)


def _parse_farm_account_closing(
    elem: ET.Element,
    *,
    opening_tag: str,
    closing_tag: str,
    transfer_tag: str,
    acquired_tag: str,
    realized_tag: str,
    use_opening: bool,
    default_rate: Decimal,
    threshold: Decimal | None = None,
) -> Decimal | None:
    """Read opening/closing farm account balance, deriving closing for input-only XML."""
    opening = _leaf_decimal(_find_child(elem, opening_tag))
    if use_opening:
        return _money(opening) if opening is not None else None
    closing = _leaf_decimal(_find_child(elem, closing_tag))
    if closing is not None:
        return _money(closing)
    transferred = _leaf_decimal(_find_child(elem, transfer_tag))
    acquired = _leaf_decimal(_find_child(elem, acquired_tag))
    realized = _leaf_decimal(_find_child(elem, realized_tag))
    if all(v is None for v in (opening, transferred, acquired, realized)):
        return None
    basis = (opening or ZERO) + (transferred or ZERO) + (acquired or ZERO) - (realized or ZERO)
    rate = _leaf_decimal(_find_child(elem, "satsForInntektsfoeringOgInntektsfradrag"))
    if rate is None:
        rate = _HUNDRED if threshold is not None and abs(basis) < threshold else default_rate
    if basis > ZERO:
        return _money(basis - _money(basis * rate / _HUNDRED))
    if basis < ZERO:
        return _money(basis + _money(abs(basis) * rate / _HUNDRED))
    return ZERO


def _parse_equity_carryforward(
    nsp_root: ET.Element,
    *,
    use_opening: bool,
    code_year: int,
) -> Decimal | None:
    ek_node = _find_child(nsp_root, "egenkapitalavstemming")
    if ek_node is not None:
        inng = _leaf_decimal(_find_child(ek_node, "inngaaendeEgenkapital"))
        if use_opening:
            return _money(inng) if inng is not None else None
        utg = _leaf_decimal(_find_child(ek_node, "utgaaendeEgenkapital"))
        if utg is not None:
            return _money(utg)
        if inng is not None:
            eq_types = codes.by_code(code_year, codes.EQUITY_CHANGE)
            running = inng
            for child in ek_node:
                if _local(child.tag) != "egenkapitalendring":
                    continue
                ctype = _leaf_text(_find_child(child, "egenkapitalendringstype")) or ""
                amt = _leaf_decimal(_find_child(child, "beloep"))
                if amt is None:
                    continue
                meta = eq_types.get(ctype)
                if meta is not None and meta.kategori == "fradrag":
                    running -= amt
                elif meta is not None and meta.kategori == "tillegg":
                    running += amt
                elif (
                    "underskudd" in ctype.lower()
                    or "negativ" in ctype.lower()
                    or "utbytte" in ctype.lower()
                    or "privat" in ctype.lower()
                ):
                    running -= amt
                else:
                    running += amt
            return _money(running)

    # Fallback: sum closing equity posts from balanseregnskap when egenkapitalavstemming is absent.
    if not use_opening:
        bal = _find_child(nsp_root, "balanseregnskap")
        ge = _find_child(bal, "gjeldOgEgenkapital") if bal is not None else None
        ek = _find_child(ge, "egenkapital") if ge is not None else None
        if ek is not None:
            post_meta = codes.posts(code_year)
            total = ZERO
            found_any = False
            for item in ek:
                if _local(item.tag) != "kapital":
                    continue
                code = _leaf_text(_find_child(item, "type")) or ""
                amt = _leaf_decimal(_find_child(item, "beloep"))
                if amt is None:
                    continue
                found_any = True
                meta = post_meta.get(("egenkapital", code))
                subtracted = (meta is not None and meta.kategori == "negativ") or code in (
                    "2080",
                    "2090",
                )
                total += -amt if subtracted else amt
            if found_any:
                return _money(total)

    return None


def parse_prior_year_documents(
    xml_documents: list[tuple[str, bytes]],
    *,
    for_year: int,
    expected_orgnr: str | None = None,
    source: str = "xml_upload",
) -> ImportedSkattemeldingPrior:
    """Parse one or more Skatteetaten XML/ZIP files into prior-year carry-forward values."""
    files = _unpack_xml_uploads(xml_documents)

    outer_roots: list[ET.Element] = []
    roots: list[ET.Element] = []
    for filename, data in files:
        root = _parse_xml_safe(data, filename=filename)
        outer_roots.append(root)
        roots.extend(_unwrap_documents(root))

    expected_digits = _digits(expected_orgnr) if expected_orgnr else ""
    if expected_digits:
        for doc_orgnr in _extract_taxpayer_orgnrs(outer_roots, roots):
            if doc_orgnr != expected_digits:
                raise InvalidSkattemeldingImportError(
                    f"Skattemeldingsfilen gjelder organisasjonsnummer {doc_orgnr}, ikke "
                    f"{expected_digits}."
                )

    roots = _deduplicate_nsp_roots(roots)
    doc_year = _extract_year(roots)
    use_opening = doc_year is not None and doc_year >= for_year
    code_year = doc_year if (doc_year in codes.YEARS) else max(codes.YEARS)

    saldi_by_group: dict[str, ImportedSaldoOpening] = {}
    individual_saldi: list[ImportedSaldoOpening] = []
    gtk_total: Decimal | None = None
    temp_diffs: list[ImportedTempDiff] = []
    fremfoert_underskudd: Decimal | None = None
    best_closing_loss: Decimal | None = None
    best_year_loss: Decimal | None = None
    best_prior_loss: Decimal | None = None
    inngaaende_egenkapital: Decimal | None = None
    jordbrukskonto_ib: Decimal | None = None
    toemmerkonto_ib: Decimal | None = None
    notes: list[str] = []
    saw_recognized_doc = False

    for root in roots:
        loc = _local(root.tag)
        if loc == "naeringsspesifikasjon":
            saw_recognized_doc = True

            # 1. Fixed assets: saldogrupper + gevinst- og tapskonto.
            anlegg = _find_child(root, "spesifikasjonAvAnleggsmiddel")
            if anlegg is not None:
                for child in anlegg:
                    cloc = _local(child.tag)
                    if cloc == "saldoavskrevetAnleggsmiddel":
                        parsed_saldo = _parse_saldo_closing(child, use_opening=use_opening)
                        if parsed_saldo is not None and parsed_saldo.opening_value != ZERO:
                            if parsed_saldo.saldogruppe in _INDIVIDUAL_SALDO_GROUPS:
                                individual_saldi.append(parsed_saldo)
                            else:
                                existing = saldi_by_group.get(parsed_saldo.saldogruppe)
                                if existing is not None:
                                    saldi_by_group[parsed_saldo.saldogruppe] = ImportedSaldoOpening(
                                        saldogruppe=parsed_saldo.saldogruppe,
                                        label=existing.label,
                                        opening_value=_money(
                                            existing.opening_value + parsed_saldo.opening_value
                                        ),
                                        rate_percent=(
                                            existing.rate_percent or parsed_saldo.rate_percent
                                        ),
                                    )
                                else:
                                    saldi_by_group[parsed_saldo.saldogruppe] = parsed_saldo
                    elif cloc == "gevinstOgTapskonto":
                        gtk_val = _parse_gtk_closing(child, use_opening=use_opening)
                        if gtk_val is not None and gtk_val != ZERO:
                            gtk_total = _money((gtk_total or ZERO) + gtk_val)

            # 2. Midlertidige forskjeller.
            forskjell = _find_child(root, "forskjellMellomRegnskapsmessigOgSkattemessigVerdi")
            if forskjell is not None:
                for child in forskjell:
                    if _local(child.tag) != "midlertidigForskjell":
                        continue
                    ftype = (
                        _leaf_text(_find_child(child, "midlertidigForskjellstype")) or ""
                    ).strip()
                    if not ftype:
                        continue
                    regn_cur = _leaf_decimal(_find_child(child, "regnskapsmessigVerdi"))
                    skatt_cur = _leaf_decimal(_find_child(child, "skattemessigVerdi"))
                    regn_prev = _leaf_decimal(
                        _find_child(child, "regnskapsmessigVerdiForrigeInntektsaar")
                    )
                    skatt_prev = _leaf_decimal(
                        _find_child(child, "skattemessigVerdiForrigeInntektsaar")
                    )
                    besk = (_leaf_text(_find_child(child, "beskrivelse")) or "").strip() or None
                    if use_opening:
                        if any(v is not None for v in (regn_cur, skatt_cur, regn_prev, skatt_prev)):
                            temp_diffs.append(
                                ImportedTempDiff(
                                    type=ftype,
                                    regnskapsmessig=_money(regn_cur)
                                    if regn_cur is not None
                                    else None,
                                    skattemessig=_money(skatt_cur)
                                    if skatt_cur is not None
                                    else None,
                                    regnskapsmessig_forrige=(
                                        _money(regn_prev) if regn_prev is not None else None
                                    ),
                                    skattemessig_forrige=(
                                        _money(skatt_prev) if skatt_prev is not None else None
                                    ),
                                    beskrivelse=besk,
                                )
                            )
                    # Shift prior year's closing values into this year's prior-year columns.
                    elif regn_cur is not None or skatt_cur is not None:
                        temp_diffs.append(
                            ImportedTempDiff(
                                type=ftype,
                                regnskapsmessig=None,
                                skattemessig=None,
                                regnskapsmessig_forrige=(
                                    _money(regn_cur) if regn_cur is not None else None
                                ),
                                skattemessig_forrige=(
                                    _money(skatt_cur) if skatt_cur is not None else None
                                ),
                                beskrivelse=besk,
                            )
                        )

            # 3. Equity opening carry-forward.
            eq_val = _parse_equity_carryforward(root, use_opening=use_opening, code_year=code_year)
            if eq_val is not None:
                inngaaende_egenkapital = eq_val

            # 4. ENK landbruk: jordbrukskonto / skogOgToemmerkonto (incl. input-only XML).
            eff_year = doc_year if doc_year is not None else (for_year - 1)
            jordbruk = _find_child(root, "jordbruk")
            if jordbruk is not None:
                jk = _find_child(jordbruk, "jordbrukskonto")
                if jk is not None:
                    jk_val = _parse_farm_account_closing(
                        jk,
                        opening_tag="inngaaendeVerdiPaaJordbrukskonto",
                        closing_tag="utgaaendeVerdiPaaJordbrukskonto",
                        transfer_tag="andelAvDriftsresultatSomOverfoeresTilJordbrukskonto",
                        acquired_tag="inngaaendeVerdiFraErvervetJordbrukskonto",
                        realized_tag="verdiPaaAndelAvRealisertJordbrukskonto",
                        use_opening=use_opening,
                        default_rate=Decimal("85") if eff_year == 2025 else Decimal("80"),
                    )
                    if jk_val is not None:
                        jordbrukskonto_ib = jk_val
            skogbruk = _find_child(root, "skogbruk")
            if skogbruk is not None:
                tk = _find_child(skogbruk, "skogOgToemmerkonto")
                if tk is not None:
                    tk_val = _parse_farm_account_closing(
                        tk,
                        opening_tag="inngaaendeVerdiPaaToemmerkonto",
                        closing_tag="utgaaendeVerdiPaaToemmerkonto",
                        transfer_tag="andelAvDriftsresultatSomOverfoeresTilToemmerkonto",
                        acquired_tag="inngaaendeVerdiFraErvervetToemmerkonto",
                        realized_tag="verdiPaaAndelAvRealisertToemmerkonto",
                        use_opening=use_opening,
                        default_rate=Decimal("20"),
                        threshold=Decimal("30000"),
                    )
                    if tk_val is not None:
                        toemmerkonto_ib = tk_val

        elif loc in ("skattemelding", "skattemeldingUpersonlig"):
            saw_recognized_doc = True
            # Read mainland ordinary loss carryforward strictly along XSD paths
            # (plus direct root children for minimal snippets) so Svalbard,
            # continental shelf (sokkel), and petroleum-land loss blocks never
            # overwrite mainland figures.
            iou = _find_child(root, "inntektOgUnderskudd")
            if iou is not None:
                utf = _find_child(iou, "underskuddTilFremfoering")
                if utf is not None:
                    val = _leaf_decimal(_find_child(utf, "fremfoerbartUnderskuddIInntekt"))
                    if val is not None and val >= ZERO:
                        best_closing_loss = _money(val)
                    val = _leaf_decimal(_find_child(utf, "fremfoertUnderskuddFraTidligereAar"))
                    if val is not None and val >= ZERO:
                        best_prior_loss = _money(val)
                val = _leaf_decimal(_find_child(iou, "samletUnderskudd"))
                if val is not None and val > ZERO:
                    best_year_loss = _money(val)
            else:
                val = _leaf_decimal(_find_child(root, "fremfoerbartUnderskuddIInntekt"))
                if val is not None and val >= ZERO:
                    best_closing_loss = _money(val)
                val = _leaf_decimal(_find_child(root, "fremfoertUnderskuddFraTidligereAar"))
                if val is not None and val >= ZERO:
                    best_prior_loss = _money(val)
                val = _leaf_decimal(_find_child(root, "samletUnderskudd"))
                if val is not None and val > ZERO:
                    best_year_loss = _money(val)
            andre_forhold = _find_child(root, "andreForhold")
            if andre_forhold is not None:
                val = _leaf_decimal(
                    _find_child(andre_forhold, "fremfoertUnderskuddFraTidligereAar")
                )
                if val is not None and val >= ZERO:
                    best_prior_loss = _money(val)

    en = is_english()
    if use_opening:
        if best_prior_loss is not None:
            fremfoert_underskudd = best_prior_loss
    elif best_closing_loss is not None:
        fremfoert_underskudd = best_closing_loss
    elif best_year_loss is not None:
        fremfoert_underskudd = best_year_loss
    elif best_prior_loss is not None:
        fremfoert_underskudd = best_prior_loss
        notes.append(
            "The XML file was missing the calculated closing tax loss carryforward "
            "(fremfoerbartUnderskuddIInntekt), so last year's opening loss was used as "
            "the starting point. Verify the amount."
            if en
            else "XML-filen manglet beregnet utgående fremførbart underskudd "
            "(fremfoerbartUnderskuddIInntekt), så fjorårets inngående underskudd "
            "ble brukt som utgangspunkt. Kontroller beløpet."
        )

    if not saw_recognized_doc:
        raise InvalidSkattemeldingImportError(
            "Fant ingen næringsspesifikasjon eller skattemelding i filen. Last opp XML fra "
            "Skatteetaten eller fjorårets årsoppgjørsprogram (eventuelt som ZIP)."
        )

    has_any_data = any(
        [
            fremfoert_underskudd is not None,
            inngaaende_egenkapital is not None,
            bool(temp_diffs),
            bool(saldi_by_group),
            bool(individual_saldi),
            gtk_total is not None,
            jordbrukskonto_ib is not None,
            toemmerkonto_ib is not None,
        ]
    )
    if not has_any_data:
        notes.append(
            "The file was parsed without errors, but contained no depreciation pools, "
            "tax loss carryforward, temporary differences, or equity reconciliation to "
            "carry forward."
            if en
            else "Filen ble lest uten feil, men inneholdt ingen saldogrupper, fremførbart "
            "underskudd, midlertidige forskjeller eller egenkapitalavstemming å overføre."
        )
    else:
        yr_text = str(doc_year) if doc_year is not None else str(for_year - 1)
        if use_opening:
            notes.append(
                f"Read opening balances directly from tax return file for {yr_text}."
                if en
                else f"Leste inngående verdier direkte fra skattemeldingsfil for {yr_text}."
            )
        else:
            notes.append(
                f"Carried forward closing balances from {yr_text} as opening balances for "
                f"{for_year}."
                if en
                else f"Overførte utgående verdier fra {yr_text} som inngående verdier for "
                f"{for_year}."
            )

    all_saldi = tuple(
        sorted(
            [*saldi_by_group.values(), *individual_saldi],
            key=lambda s: (s.saldogruppe, s.label),
        )
    )
    return ImportedSkattemeldingPrior(
        source=source,
        source_year=doc_year,
        fremfoert_underskudd=fremfoert_underskudd,
        inngaaende_egenkapital=inngaaende_egenkapital,
        midlertidige_forskjeller=tuple(temp_diffs),
        saldi=all_saldi,
        gevinst_og_tapskonto=gtk_total,
        jordbrukskonto_inngaaende=jordbrukskonto_ib,
        toemmerkonto_inngaaende=toemmerkonto_ib,
        notes=notes,
    )


__all__ = [
    "ImportedSaldoOpening",
    "ImportedSkattemeldingPrior",
    "ImportedTempDiff",
    "parse_prior_year_documents",
]
