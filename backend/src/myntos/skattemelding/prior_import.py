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
from myntos.skattemelding import codes
from myntos.skattemelding.errors import InvalidSkattemeldingImportError

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_HUNDRED = Decimal("100")
_MAX_UPLOAD_FILES = 200
_MAX_UNPACKED_BYTES = 25 * 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024

_VALID_SALDOGRUPPER = frozenset({"a", "b", "c", "c2", "d", "e", "f", "g", "h", "i", "j"})
_NEGATIVE_SALDO_CARRY = frozenset({"a", "c", "c2", "d", "j"})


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
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def _money(val: Decimal) -> Decimal:
    if not val.is_finite() or abs(val.adjusted()) > 15:
        raise InvalidSkattemeldingImportError(
            "XML-filen inneholder et beløp utenfor gyldig tallområde."
        )
    try:
        return val.quantize(_CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as err:
        raise InvalidSkattemeldingImportError(
            "XML-filen inneholder et ugyldig beløp som ikke kan avrundes."
        ) from err


def _parse_decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace("\u00a0", "").replace(" ", "").replace("\u2212", "-")
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not val.is_finite() or abs(val.adjusted()) > 15:
        return None
    return val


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
    chunks: list[bytes] = []
    read_total = 0
    try:
        with zf.open(info) as stream:
            while chunk := stream.read(_ZIP_CHUNK_BYTES):
                read_total += len(chunk)
                if read_total > remaining_bytes:
                    raise InvalidSkattemeldingImportError(
                        "De opplastede filene er for store (maks 25 MB utpakket)."
                    )
                chunks.append(chunk)
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
        raise InvalidSkattemeldingImportError(
            f"Kunne ikke pakke ut «{info.filename}» fra ZIP-arkivet «{archive_name}»."
        ) from err
    return b"".join(chunks)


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
            except zipfile.BadZipFile as err:
                raise InvalidSkattemeldingImportError(
                    f"Kunne ikke åpne ZIP-arkivet «{filename}»."
                ) from err
            with zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    inner = info.filename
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


def _extract_year(roots: list[ET.Element]) -> int | None:
    for root in roots:
        for child in root:
            if _local(child.tag) == "inntektsaar":
                txt = _leaf_text(child)
                if txt and txt.isdigit():
                    return int(txt)
        for elem in root.iter():
            if _local(elem.tag) == "inntektsaar":
                txt = _leaf_text(elem)
                if txt and txt.isdigit():
                    return int(txt)
    return None


def _extract_orgnr(roots: list[ET.Element]) -> str | None:
    for root in roots:
        for elem in root.iter():
            if _local(elem.tag) == "organisasjonsnummer":
                d = _digits(_leaf_text(elem))
                if len(d) == 9:
                    return d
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
        _leaf_decimal(_find_child(elem, "gevinstVedRealisasjonOgUttak"))
        or _leaf_decimal(_find_child(elem, "gevinstOverfoertTilGevinstOgTapskonto"))
        or ZERO
    )
    loss = (
        _leaf_decimal(_find_child(elem, "tapVedRealisasjonOgUttak"))
        or _leaf_decimal(_find_child(elem, "tapOverfoertTilGevinstOgTapskonto"))
        or ZERO
    )
    basis = opening + gain - loss
    rate = _leaf_decimal(_find_child(elem, "satsForInntektsfoeringOgInntektsfradrag"))
    sats = rate if rate is not None else Decimal("20")
    adj = _money(basis * sats / _HUNDRED)
    return _money(basis - adj)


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

    roots: list[ET.Element] = []
    for filename, data in files:
        root = _parse_xml_safe(data, filename=filename)
        roots.extend(_unwrap_documents(root))

    doc_orgnr = _extract_orgnr(roots)
    if expected_orgnr and doc_orgnr and _digits(expected_orgnr) != doc_orgnr:
        raise InvalidSkattemeldingImportError(
            f"Skattemeldingsfilen gjelder organisasjonsnummer {doc_orgnr}, ikke "
            f"{_digits(expected_orgnr)}."
        )

    doc_year = _extract_year(roots)
    use_opening = doc_year is not None and doc_year >= for_year
    code_year = doc_year if (doc_year in codes.YEARS) else max(codes.YEARS)

    saldi_by_group: dict[str, ImportedSaldoOpening] = {}
    gtk_total: Decimal | None = None
    temp_diffs: list[ImportedTempDiff] = []
    fremfoert_underskudd: Decimal | None = None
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
                            existing = saldi_by_group.get(parsed_saldo.saldogruppe)
                            if existing is not None:
                                saldi_by_group[parsed_saldo.saldogruppe] = ImportedSaldoOpening(
                                    saldogruppe=parsed_saldo.saldogruppe,
                                    label=existing.label,
                                    opening_value=_money(
                                        existing.opening_value + parsed_saldo.opening_value
                                    ),
                                    rate_percent=existing.rate_percent or parsed_saldo.rate_percent,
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

            # 4. ENK landbruk: jordbrukskonto / skogOgToemmerkonto.
            jordbruk = _find_child(root, "jordbruk")
            if jordbruk is not None:
                jk = _find_child(jordbruk, "jordbrukskonto")
                if jk is not None:
                    jk_val = (
                        _leaf_decimal(_find_child(jk, "inngaaendeVerdiPaaJordbrukskonto"))
                        if use_opening
                        else _leaf_decimal(_find_child(jk, "utgaaendeVerdiPaaJordbrukskonto"))
                    )
                    if jk_val is not None:
                        jordbrukskonto_ib = _money(jk_val)
            skogbruk = _find_child(root, "skogbruk")
            if skogbruk is not None:
                tk = _find_child(skogbruk, "skogOgToemmerkonto")
                if tk is not None:
                    tk_val = (
                        _leaf_decimal(_find_child(tk, "inngaaendeVerdiPaaToemmerkonto"))
                        if use_opening
                        else _leaf_decimal(_find_child(tk, "utgaaendeVerdiPaaToemmerkonto"))
                    )
                    if tk_val is not None:
                        toemmerkonto_ib = _money(tk_val)

        elif loc in ("skattemelding", "skattemeldingUpersonlig"):
            saw_recognized_doc = True
            # Look for underskuddTilFremfoering under inntektOgUnderskudd (AS) or anywhere in doc.
            prior_loss: Decimal | None = None
            closing_loss: Decimal | None = None
            year_loss: Decimal | None = None
            for elem in root.iter():
                eloc = _local(elem.tag)
                if eloc == "fremfoerbartUnderskuddIInntekt":
                    val = _leaf_decimal(elem)
                    if val is not None and val >= ZERO:
                        closing_loss = _money(val)
                elif eloc == "fremfoertUnderskuddFraTidligereAar":
                    val = _leaf_decimal(elem)
                    if val is not None and val >= ZERO:
                        prior_loss = _money(val)
                elif eloc == "samletUnderskudd":
                    val = _leaf_decimal(elem)
                    if val is not None and val > ZERO:
                        year_loss = _money(val)

            if use_opening:
                if prior_loss is not None:
                    fremfoert_underskudd = prior_loss
            elif closing_loss is not None:
                fremfoert_underskudd = closing_loss
            elif year_loss is not None:
                fremfoert_underskudd = year_loss
            elif prior_loss is not None:
                fremfoert_underskudd = prior_loss
                notes.append(
                    "XML-filen manglet beregnet utgående fremførbart underskudd "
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
            gtk_total is not None,
            jordbrukskonto_ib is not None,
            toemmerkonto_ib is not None,
        ]
    )
    if not has_any_data:
        notes.append(
            "Filen ble lest uten feil, men inneholdt ingen saldogrupper, fremførbart "
            "underskudd, midlertidige forskjeller eller egenkapitalavstemming å overføre."
        )
    else:
        yr_text = str(doc_year) if doc_year is not None else str(for_year - 1)
        if use_opening:
            notes.append(f"Leste inngående verdier direkte fra skattemeldingsfil for {yr_text}.")
        else:
            notes.append(
                f"Overførte utgående verdier fra {yr_text} som inngående verdier for {for_year}."
            )

    return ImportedSkattemeldingPrior(
        source=source,
        source_year=doc_year,
        fremfoert_underskudd=fremfoert_underskudd,
        inngaaende_egenkapital=inngaaende_egenkapital,
        midlertidige_forskjeller=tuple(temp_diffs),
        saldi=tuple(sorted(saldi_by_group.values(), key=lambda s: s.saldogruppe)),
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
