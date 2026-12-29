"""The MVA-melding: built from ledger lines, written as Skatteetaten's XML.

Pure functions over plain values, like :mod:`myntos.domain.ledger.posting`: no
session and no I/O, so the rules that decide what a company tells Skatteetaten it
owes are testable without a database and live in one place.

**Aggregation.** The melding is ``GROUP BY (mvaKode, spesifikasjon, sats)`` over
the period's taxed lines (:mod:`.codes` says how each kind of code is reported).
A reversal mirrors its original's tax amounts onto the other side, so the pair
nets to zero here without any special-casing; the same goes for a kreditnota.

**Whole kroner.** The ledger holds øre and the melding may not: rule R082
refuses any ``grunnlag``, ``merverdiavgift`` or ``fastsattMerverdiavgift`` with
decimals («Innsendte beløp skal ikke inneholde desimaler», ugyldig), and has
since December 2021. An earlier version of this module reported øre, believing
rounding would push ``grunnlag * sats`` outside Skatteetaten's tolerance. That
tolerance (±1 krone a line, at least ±10, in their FAQ) is there for exactly
this rounding. The first real company's check came back «Kode 1: Innsendte
beløp kan ikke inneholde desimaler» (2026-11-02); TT02 had passed the same code
because its test melding happened to be in whole kroner. So each line is
rounded on its own, half away from zero, and ``fastsattMerverdiavgift`` is the
sum of the rounded lines, which R018 checks: the rounded sum of øre lines can
be a krone or more off it. The VAT as booked stays on the melding beside them
(``booked_output_vat``, ``booked_input_vat``), because the settlement moves
that off 2700 and 2710 and books the difference on 7740 (:mod:`.service`).

**Two documents.** The melding itself (``mvaMeldingDto``, namespaced, from
``no.skatteetaten.fastsetting.avgift.mva.skattemeldingformerverdiavgift.v1.0.xsd``)
and the envelope Altinn reads first (``mvaMeldingInnsending``). The envelope is
written **without** a namespace, because that is what Skatteetaten's examples
do and what the app itself stored when it read one back
(``example_files/feedback/exampleSuccessfulFeedback17062021/konvolutt.xml``).
The XSD declares a target namespace for it all the same; if the app ever starts
insisting, the 409 on ``process/next`` names the element.

**Two answers.** The validation result and the payment information come back as
XML and are parsed here, namespace-agnostically, because the validation result
has been published in two shapes and the user has to be shown what it says in
either.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from xml.parsers import expat

from myntos.core.amount_parse import parse_optional_decimal_or_none
from myntos.core.xml_safe import (
    DeclarationRefusedError,
    parse_xml_clark,
    serialize_xml_bytes,
    strip_illegal_xml_chars,
)
from myntos.core.xml_safe import child_text as _text
from myntos.core.xml_safe import find_child as _find
from myntos.core.xml_safe import find_children as _children
from myntos.domain.mva.codes import (
    DISPLAY_ORDER,
    MVA_CODES,
    OMVENDT_AVGIFTSPLIKT_CODES,
    SPESIFIKASJON_CODES,
    CodeKind,
    Meldingskategori,
    Spesifikasjon,
)
from myntos.domain.mva.periods import Termin

MELDING_NAMESPACE = "no:skatteetaten:fastsetting:avgift:mva:skattemeldingformerverdiavgift:v1.0"

# What Skatteetaten is told wrote the melding. The name is the product's; the
# version is the backend package's, so a melding can be traced to the code that
# built it.
SYSTEM_NAME = "Myntos"

# The filename the melding is uploaded under, and the vedlegg entry in the
# envelope that has to name it: Altinn refuses process/next when the envelope's
# list of files and the instance's disagree.
MELDING_FILENAME = "mva-melding.xml"

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_KRONE = Decimal("1")
_ORGNR_RE = re.compile(r"^[0-9]{9}$")


class MeldingError(ValueError):
    """The ledger holds something the melding cannot express."""


@dataclass(frozen=True)
class TaxedLine:
    """One ledger line carrying tax information, as the aggregator needs it.

    ``base`` is unsigned, like ``tax_base`` on the ledger line, and ``is_debit``
    says which side it sits on. The tax amounts are the two SAF-T columns as
    stored; exactly one of them is non-zero on any real line.
    """

    code: str
    rate: Decimal
    is_debit: bool
    base: Decimal
    debit_tax: Decimal
    credit_tax: Decimal
    # ``vat_specification`` off the ledger line: uttak, tapPåKrav, justering or
    # tilbakeføringAvInngåendeMerverdiavgift, and None on every ordinary line.
    spesifikasjon: str | None = None


@dataclass(frozen=True)
class Spesifikasjonslinje:
    mva_kode: str
    merverdiavgift: Decimal
    # Absent on an input (deduction) line, present on every output line.
    grunnlag: Decimal | None = None
    sats: Decimal | None = None
    spesifikasjon: str | None = None

    @property
    def is_deduction(self) -> bool:
        return self.grunnlag is None


@dataclass(frozen=True)
class Melding:
    termin: Termin
    category: Meldingskategori
    orgnr: str | None
    # In whole kroner, as reported.
    lines: tuple[Spesifikasjonslinje, ...]
    # The two totals as booked, in øre, before the lines were rounded. What the
    # settlement moves off 2700 and 2710 and what those accounts are reconciled
    # against: compared with the rounded figures, every term would show its
    # rounding as something booked without a VAT code.
    booked_output_vat: Decimal
    booked_input_vat: Decimal

    @property
    def fastsatt_merverdiavgift(self) -> Decimal:
        """What the period comes to: positive is owed, negative is refunded."""
        return sum((line.merverdiavgift for line in self.lines), start=ZERO)

    @property
    def output_vat(self) -> Decimal:
        return sum((ln.merverdiavgift for ln in self.lines if not ln.is_deduction), start=ZERO)

    @property
    def input_vat(self) -> Decimal:
        return -sum((ln.merverdiavgift for ln in self.lines if ln.is_deduction), start=ZERO)

    @property
    def booked_fastsatt(self) -> Decimal:
        return self.booked_output_vat - self.booked_input_vat

    @property
    def rounding(self) -> Decimal:
        """What rounding to whole kroner took off the term: booked less reported."""
        return self.booked_fastsatt - self.fastsatt_merverdiavgift


# --- Aggregation ------------------------------------------------------------------


@dataclass
class _Sum:
    grunnlag: Decimal = ZERO
    merverdiavgift: Decimal = ZERO


def aggregate(
    lines: Iterable[TaxedLine],
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
) -> tuple[Spesifikasjonslinje, ...]:
    """Group the period's taxed lines into specification lines, in øre as booked.

    :func:`build` rounds them to the kroner the melding reports.

    Codes the melding never carries must already be filtered out by the caller
    (``TaxCode.is_reportable``); a code that is reportable and still unknown
    here raises, naming it. Reporting it as *something* would be a guess on a
    document the company signs.

    For ``omvendtAvgiftsplikt`` (mval § 3-30, businesses not registered in
    Merverdiavgiftsregisteret buying remotely deliverable services from abroad),
    only reverse-charge codes in :data:`OMVENDT_AVGIFTSPLIKT_CODES` are
    reportable, and they are reported on the output side **only** with no input
    deduction line.
    """
    outputs: dict[tuple[str, Decimal, str | None], _Sum] = {}
    inputs: dict[tuple[str, str | None], _Sum] = {}
    reverse_charge_only = category is Meldingskategori.OMVENDT_AVGIFTSPLIKT

    for line in lines:
        known = MVA_CODES.get(line.code)
        if known is None:
            raise MeldingError(
                f"mva-kode {line.code} kan ikke rapporteres i mva-meldingen ennå; "
                "ta kontakt med oss før du sender"
            )
        if reverse_charge_only and line.code not in OMVENDT_AVGIFTSPLIKT_CODES:
            raise MeldingError(
                f"mva-kode {line.code} kan ikke rapporteres i en melding for omvendt "
                "avgiftsplikt; bruk en kode for tjenester fra utlandet (86-89) eller "
                "omvendt avgiftsplikt (91-92)"
            )
        spes = line.spesifikasjon
        if spes is not None:
            # Refused rather than reported as written. A spesifikasjon on a code
            # the list does not pair it with is a melding Skatteetaten rejects,
            # and dropping the word would report an uttak as an ordinary sale.
            try:
                allowed = SPESIFIKASJON_CODES.get(Spesifikasjon(spes), frozenset())
            except ValueError:
                allowed = frozenset()
            if line.code not in allowed:
                raise MeldingError(
                    f"spesifikasjonen «{spes}» kan ikke rapporteres med mva-kode {line.code}"
                )
        signed_base = -line.base if line.is_debit else line.base
        # Credit is the side output VAT is owed on. A sale credits revenue; a
        # purchase, including an import, debits a cost.
        credit_tax = line.credit_tax - line.debit_tax

        if known.kind is CodeKind.UTGAAENDE:
            bucket = outputs.setdefault((line.code, line.rate, spes), _Sum())
            bucket.grunnlag += signed_base
            bucket.merverdiavgift += credit_tax
        elif known.kind is CodeKind.INNGAAENDE:
            # A tap på krav, a justering and a tilbakeføring are reported in the
            # shape of a deduction, merverdiavgift alone, and the sign is the
            # tax side as posted: a tilbakeføring is VAT owed back, so positive.
            inputs.setdefault((line.code, spes), _Sum()).merverdiavgift += credit_tax
        else:
            # The buyer owes the VAT on a purchase, so the signs flip: a debit
            # (the purchase) is a positive basis and a positive amount owed.
            bucket = outputs.setdefault((line.code, line.rate, spes), _Sum())
            bucket.grunnlag -= signed_base
            bucket.merverdiavgift -= credit_tax
            if known.deductible and not reverse_charge_only:
                inputs.setdefault((line.code, spes), _Sum()).merverdiavgift += credit_tax

    result: list[Spesifikasjonslinje] = []
    for (code, rate, spes), total in outputs.items():
        if total.grunnlag == ZERO and total.merverdiavgift == ZERO:
            # A sale and its kreditnota in the same period. Reporting a line of
            # zeros adds nothing and invites a question about it.
            continue
        result.append(
            Spesifikasjonslinje(
                mva_kode=code,
                grunnlag=total.grunnlag,
                sats=rate,
                merverdiavgift=total.merverdiavgift,
                spesifikasjon=spes,
            )
        )
    for (code, spes), total in inputs.items():
        if total.merverdiavgift == ZERO:
            continue
        result.append(
            Spesifikasjonslinje(
                mva_kode=code, merverdiavgift=total.merverdiavgift, spesifikasjon=spes
            )
        )

    order = {code: position for position, code in enumerate(DISPLAY_ORDER)}
    result.sort(
        key=lambda ln: (
            order.get(ln.mva_kode, len(order)),
            # The output side of a reverse-charge code before its deduction.
            ln.is_deduction,
            # The ordinary line of a code before its specified ones, which is
            # where Skatteetaten's example puts them too.
            ln.spesifikasjon is not None,
            ln.spesifikasjon or "",
            -(ln.sats or ZERO),
        )
    )
    return tuple(result)


def in_kroner(value: Decimal) -> Decimal:
    """``value`` rounded to whole kroner, half away from zero, still written with øre.

    ``9718.00``, not ``9718``: the snapshot and the fingerprint of a filing
    store amounts as strings, and those of meldinger already filed in whole
    kroner then stay what they were. Negative zero (for example ``-0.25``
    rounded to ``-0``) is normalized to positive ``0.00`` so neither XML nor
    ``lines_snapshot``/``content_hash`` ever emit ``-0`` / ``-0.00``.
    """
    rounded = value.quantize(_KRONE, rounding=ROUND_HALF_UP)
    return ZERO if rounded == ZERO else rounded.quantize(_ORE)


def _reported(line: Spesifikasjonslinje) -> Spesifikasjonslinje | None:
    """The line in whole kroner, or ``None`` when nothing of it is left to report."""
    grunnlag = None if line.grunnlag is None else in_kroner(line.grunnlag)
    merverdiavgift = in_kroner(line.merverdiavgift)
    if merverdiavgift == ZERO and (grunnlag is None or grunnlag == ZERO):
        # Under half a krone for a whole term. Its øre are still in the booked
        # totals, and reach 7740 with the rest of the rounding.
        return None
    return replace(line, grunnlag=grunnlag, merverdiavgift=merverdiavgift)


def build(
    lines: Iterable[TaxedLine],
    *,
    termin: Termin,
    category: Meldingskategori,
    orgnr: str | None,
) -> Melding:
    booked = aggregate(lines, category=category)
    return Melding(
        termin=termin,
        category=category,
        orgnr=orgnr,
        lines=tuple(line for line in map(_reported, booked) if line is not None),
        booked_output_vat=sum(
            (ln.merverdiavgift for ln in booked if not ln.is_deduction), start=ZERO
        ),
        booked_input_vat=-sum((ln.merverdiavgift for ln in booked if ln.is_deduction), start=ZERO),
    )


# --- Formatting -------------------------------------------------------------------


def format_amount(value: Decimal) -> str:
    """An amount as the melding takes it: whole kroner, never in exponent form.

    The amounts arrive rounded already (:func:`in_kroner`); this drops the
    ``.00``. TT02 accepted ``10000.00``, but R082 is about decimals, and a plain
    integer leaves it nothing to read.
    """
    rounded = value.quantize(_KRONE, rounding=ROUND_HALF_UP)
    return "0" if rounded == 0 else format(rounded, "f")


def format_sats(rate: Decimal) -> str:
    """A fraction as the code list writes the rate: ``25``, ``15``, ``11,11``.

    With a comma. ``sats.xml`` spells 11,11 % that way and the examples follow
    it, and the field is a string in the XSD, so ``11.11`` would be a different
    value rather than a different format.
    """
    percent = (rate * 100).quantize(_ORE)
    text = format(percent.normalize(), "f")
    return text.replace(".", ",")


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    child = ET.SubElement(parent, tag)
    if text is not None:
        child.text = strip_illegal_xml_chars(text)
    return child


def _period(parent: ET.Element, termin: Termin, tag: str) -> None:
    period = _sub(parent, tag)
    _sub(_sub(period, "periode"), termin.period_type.element, termin.name)
    _sub(period, "aar", str(termin.year))


def _require_orgnr(orgnr: str | None) -> str:
    cleaned = (orgnr or "").strip()
    if not _ORGNR_RE.fullmatch(cleaned):
        raise MeldingError("MVA-melding krever et 9-sifret organisasjonsnummer.")
    return cleaned


def melding_xml(
    melding: Melding,
    *,
    reference: str,
    system_version: str,
    merknad: str | None = None,
) -> bytes:
    """The ``mvaMeldingDto`` document, element order as the XSD's sequence.

    ``reference`` is ``regnskapssystemsreferanse``, unique per submission. The
    filing's own id is used, so a melding seen in Altinn can be found again here.
    """
    orgnr = _require_orgnr(melding.orgnr)
    ns = f"{{{MELDING_NAMESPACE}}}"
    root = ET.Element(f"{ns}mvaMeldingDto")

    innsending = ET.SubElement(root, f"{ns}innsending")
    ET.SubElement(innsending, f"{ns}regnskapssystemsreferanse").text = strip_illegal_xml_chars(
        reference
    )
    system = ET.SubElement(innsending, f"{ns}regnskapssystem")
    ET.SubElement(system, f"{ns}systemnavn").text = SYSTEM_NAME
    ET.SubElement(system, f"{ns}systemversjon").text = strip_illegal_xml_chars(system_version)

    grunnlag = ET.SubElement(root, f"{ns}skattegrunnlagOgBeregnetSkatt")
    periode = ET.SubElement(grunnlag, f"{ns}skattleggingsperiode")
    ET.SubElement(
        ET.SubElement(periode, f"{ns}periode"), f"{ns}{melding.termin.period_type.element}"
    ).text = melding.termin.name
    ET.SubElement(periode, f"{ns}aar").text = str(melding.termin.year)
    ET.SubElement(grunnlag, f"{ns}fastsattMerverdiavgift").text = format_amount(
        melding.fastsatt_merverdiavgift
    )
    for line in melding.lines:
        element = ET.SubElement(grunnlag, f"{ns}mvaSpesifikasjonslinje")
        ET.SubElement(element, f"{ns}mvaKode").text = line.mva_kode
        if line.spesifikasjon is not None:
            ET.SubElement(element, f"{ns}spesifikasjon").text = line.spesifikasjon
        if line.grunnlag is not None:
            ET.SubElement(element, f"{ns}grunnlag").text = format_amount(line.grunnlag)
        if line.sats is not None:
            ET.SubElement(element, f"{ns}sats").text = format_sats(line.sats)
        ET.SubElement(element, f"{ns}merverdiavgift").text = format_amount(line.merverdiavgift)

    # Required, and empty: the KID inside it is for refunds paid by KID, which
    # is not how a company receives one. The refund goes to the account
    # Skatteetaten holds for the orgnr.
    ET.SubElement(root, f"{ns}betalingsinformasjon")
    skattepliktig = ET.SubElement(root, f"{ns}skattepliktig")
    ET.SubElement(skattepliktig, f"{ns}organisasjonsnummer").text = orgnr
    ET.SubElement(root, f"{ns}meldingskategori").text = melding.category.value
    if merknad:
        cleaned_merknad = strip_illegal_xml_chars(merknad).strip()[:4000]
        if cleaned_merknad:
            ET.SubElement(
                ET.SubElement(root, f"{ns}merknad"), f"{ns}beskrivelse"
            ).text = cleaned_merknad
    return serialize_xml_bytes(root, default_namespace=MELDING_NAMESPACE)


def envelope_xml(
    melding: Melding,
    *,
    created_by: str,
    created_at: datetime,
) -> bytes:
    """The ``mvaMeldingInnsending`` document Altinn reads before the melding.

    Everything in it has to agree with the melding and the instance, and Altinn
    checks: the orgnr against the instance owner, the category against the
    melding's, and the ``vedlegg`` list against the files actually uploaded.
    ``instansstatus`` is optional in the XSD and required by the app, which
    answers 409 without it; its value is not read by anything, and Skatteetaten's
    own examples put "Deprecated" there.
    """
    orgnr = _require_orgnr(melding.orgnr)
    timestamp = created_at.isoformat(timespec="seconds")
    root = ET.Element("mvaMeldingInnsending")
    _sub(_sub(root, "norskIdentifikator"), "organisasjonsnummer", orgnr)
    _period(root, melding.termin, "skattleggingsperiode")
    _sub(root, "meldingskategori", melding.category.value)
    _sub(root, "innsendingstype", "komplett")
    _sub(root, "instansstatus", "Deprecated")
    _sub(root, "opprettetAv", created_by[:4000])
    _sub(root, "opprettingstidspunkt", timestamp)
    vedlegg = _sub(root, "vedlegg")
    _sub(vedlegg, "vedleggstype", "mva-melding")
    _sub(vedlegg, "kildegruppe", "sluttbrukersystem")
    _sub(vedlegg, "opprettetAv", created_by[:4000])
    _sub(vedlegg, "opprettingstidspunkt", timestamp)
    fil = _sub(vedlegg, "vedleggsfil")
    _sub(fil, "filnavn", MELDING_FILENAME.removesuffix(".xml"))
    _sub(fil, "filekstensjon", "xml")
    _sub(fil, "filinnhold", "mva-melding")
    return serialize_xml_bytes(root)


# --- Reading Skatteetaten's answers -----------------------------------------------


# _parse_note: the stdlib parser, on purpose. What it reads comes from
# Skatteetaten over TLS on a token we hold, not from a user; ElementTree does
# not resolve external entities, and the expat it ships with since Python 3.12
# refuses the entity-expansion bombs bandit's S314 is about. defusedxml would be
# a dependency added to guard against a sender we already have to trust with
# the filing itself.


# The only verdicts Skatteetaten permits submitting (fail-closed: any unknown or
# unexpected status blocks submission alongside ugyldig/mangelfull). Both the
# current space-separated spelling and the older underscore-separated spelling
# are accepted.
_SUBMITTABLE = frozenset(
    {
        "ingen avvik",
        "ingen_avvik",
        "avvikende skattemelding",
        "avvikende_skattemelding",
    }
)


@dataclass(frozen=True)
class Avvik:
    sti: str
    melding: str
    alvorlighet: str | None = None
    kode: str | None = None
    mva_kode: str | None = None
    detaljer: str | None = None


@dataclass(frozen=True)
class Valideringsresultat:
    """What the validation said, in a shape a person can be shown.

    ``status`` is Skatteetaten's own word for the melding as a whole. ``ingen
    avvik`` may be sent; ``avvikende skattemelding`` may be sent and will be
    looked at, which the user is told; ``mangelfull``, ``ugyldig``, and any
    unrecognised or unreadable answer block submission (fail-closed: never
    submit on a verdict Myntos does not recognise as accepted).
    """

    status: str
    avvik: tuple[Avvik, ...] = field(default_factory=tuple)
    readable: bool = True

    @property
    def blocks_submission(self) -> bool:
        return not self.readable or self.status.strip().lower() not in _SUBMITTABLE

    @property
    def has_findings(self) -> bool:
        return bool(self.avvik) or self.status.strip().lower() != "ingen avvik"


logger = logging.getLogger(__name__)


def parse_validation(content: bytes) -> Valideringsresultat:
    try:
        root = parse_xml_clark(content)
    except (DeclarationRefusedError, expat.ExpatError, ET.ParseError):
        logger.exception("Skatteetaten MVA validation XML could not be parsed")
        return Valideringsresultat(status="uleselig svar", readable=False)

    status = _text(root, "avvikVedMeldingslevering") or _text(root, "status")
    findings: list[Avvik] = []
    # The published XSD: avvik / avviksinformasjon.
    for avvik in _children(root, "avvik"):
        for info in _children(avvik, "avviksinformasjon"):
            findings.append(
                Avvik(
                    sti=_text(avvik, "stiTilAvvik") or "",
                    mva_kode=_text(avvik, "mvaKode"),
                    melding=_text(info, "begrunnelse") or _text(info, "regelDefinisjon") or "",
                    alvorlighet=_text(info, "avvikstype"),
                    kode=_text(info, "avvikKode"),
                    detaljer=_text(info, "detaljer"),
                )
            )
    # The shape the app answers a failed process/next with:
    # valideringsfeil / valideringsDetaljer.
    for feil in _children(root, "valideringsfeil"):
        for detalj in _children(feil, "valideringsDetaljer"):
            findings.append(
                Avvik(
                    sti=_text(feil, "stiTilFeil") or "",
                    melding=_text(detalj, "feilmelding") or "",
                    alvorlighet=_text(detalj, "alvorlighetsgrad"),
                    kode=_text(detalj, "avvikKode"),
                    detaljer=_text(detalj, "informasjon"),
                )
            )
    if status is None:
        logger.error("Skatteetaten MVA validation XML had no status element")
        return Valideringsresultat(status="uleselig svar", avvik=tuple(findings), readable=False)
    return Valideringsresultat(status=status, avvik=tuple(findings))


@dataclass(frozen=True)
class Betalingsinformasjon:
    """Where and when to pay, as Skatteetaten worded it after the filing."""

    kid: str | None
    beloep: Decimal | None
    betalingsfrist: date | None
    kontonummer: str | None
    betale_til: str | None


def parse_payment(content: bytes) -> Betalingsinformasjon:
    try:
        root = parse_xml_clark(content)
    except (DeclarationRefusedError, expat.ExpatError, ET.ParseError) as error:
        logger.exception("Skatteetaten MVA payment XML could not be parsed")
        raise MeldingError("betalingsinformasjonen fra Skatteetaten kunne ikke leses") from error

    amount_text = _text(root, "beloep")
    amount = parse_optional_decimal_or_none(amount_text)
    due_text = _text(root, "betalingsfrist")
    try:
        due = date.fromisoformat(due_text[:10]) if due_text else None
    except ValueError:
        due = None
    return Betalingsinformasjon(
        kid=_text(root, "kundeidentifikasjonsnummer"),
        beloep=amount,
        betalingsfrist=due,
        kontonummer=_text(_find(root, "betalesTilKonto"), "norskKontonummer"),
        betale_til=_text(root, "betaleTil"),
    )
