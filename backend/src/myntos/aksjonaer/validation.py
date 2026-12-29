"""RF-1086 shareholder and corporate-event validation helpers.

Pure validation checks over loaded shareholder and event models against
Skatteetaten's Aksjonærregisteroppgave (RF-1086 / RF-1086-U) business rules.
Extracted from :mod:`myntos.aksjonaer.compute` to keep year-state computation
and compliance rules cleanly separated.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from myntos.aksjonaer.codes import (
    CONTINUITY_ANY_ID_REQUIRED,
    CONTINUITY_FNR_REQUIRED,
    OVERDRAGELSE_SUBTYPES,
    EventLineRole,
    EventType,
    ShareholderKind,
    event_requires_positive_line_shares,
    validate_country_code,
    validate_event_subtype,
    validate_foreign_id,
    validate_national_id,
    validate_no_isin,
    validate_share_class_code,
    validate_shareholder_orgnr,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareEvent, Shareholder
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.ledger.posting import quantize_money as _q2

ZERO = Decimal("0.00")


def event_details(event: Any) -> dict[str, Any]:
    raw = getattr(event, "details", None)
    return raw if isinstance(raw, dict) else {}


def _dec_detail(details: dict[str, Any], *keys: str) -> Decimal | None:
    for key in keys:
        val = details.get(key)
        if val is None or val == "":
            continue
        if isinstance(val, Decimal):
            return val
        if isinstance(val, bool):
            continue
        try:
            return Decimal(str(val).strip().replace(",", "."))
        except InvalidOperation:
            return None
    return None


def _int_detail(details: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        val = details.get(key)
        if val is None or val == "" or isinstance(val, bool):
            continue
        try:
            return int(val)
        except (TypeError, ValueError):
            return None
    return None


def _str_detail(details: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        val = details.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _validate_shareholder(holder: Shareholder) -> list[Finding]:
    """Validate one shareholder's identification against Skatteetaten rules."""
    findings: list[Finding] = []
    kind = holder.kind
    if kind == ShareholderKind.PERSON.value:
        if not holder.national_id:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="aksjonaer_mangler_fodselsnummer",
                    message=(
                        f"Aksjonæren «{holder.name}» mangler fødselsnummer eller D-nummer. "
                        "Skatteetaten krever 11 siffer for norske personlige aksjonærer."
                    ),
                )
            )
        else:
            try:
                validate_national_id(holder.national_id)
            except InvalidAksjonaerDataError:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="aksjonaer_ugyldig_fodselsnummer",
                        message=(
                            f"Aksjonæren «{holder.name}» har et ugyldig fødselsnummer eller "
                            "D-nummer."
                        ),
                    )
                )
    elif kind == ShareholderKind.SELSKAP.value:
        if not holder.orgnr:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="aksjonaer_mangler_orgnr",
                    message=(
                        f"Aksjonæren «{holder.name}» mangler organisasjonsnummer. "
                        "Skatteetaten krever 9 siffer for norske selskaper."
                    ),
                )
            )
        else:
            try:
                validate_shareholder_orgnr(holder.orgnr)
            except InvalidAksjonaerDataError:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="aksjonaer_ugyldig_orgnr",
                        message=f"Aksjonæren «{holder.name}» har et ugyldig organisasjonsnummer.",
                    )
                )
    # Foreign shareholder: either valid UTL id, or both name and ISO-2 country code.
    elif holder.foreign_id:
        try:
            validate_foreign_id(holder.foreign_id)
        except InvalidAksjonaerDataError:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="aksjonaer_ugyldig_utenlandsk_id",
                    message=(
                        f"Aksjonæren «{holder.name}» har en ugyldig utenlandsk ID "
                        "(må være UTL etterfulgt av 9 siffer)."
                    ),
                )
            )
    else:
        if not holder.name.strip():
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="aksjonaer_mangler_navn",
                    message="En utenlandsk aksjonær uten UTL-ID må ha navn og landkode.",
                )
            )
        try:
            validate_country_code(holder.country_code or "")
        except InvalidAksjonaerDataError:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="aksjonaer_mangler_landkode",
                    message=(
                        f"Utenlandsk aksjonær «{holder.name}» mangler gyldig landkode "
                        "(to bokstaver, for eksempel SE eller US)."
                    ),
                )
            )
    return findings


def _validate_orgnr_field(
    val: str | None, *, code: str, label: str, event_date: date, required: bool = False
) -> list[Finding]:
    if not val:
        if required:
            return [
                Finding(
                    severity=Severity.FEIL,
                    code=code,
                    message=f"Hendelsen {event_date.isoformat()} mangler {label}.",
                )
            ]
        return []
    try:
        validate_shareholder_orgnr(val)
    except InvalidAksjonaerDataError:
        return [
            Finding(
                severity=Severity.FEIL,
                code=f"{code}_ugyldig",
                message=f"Hendelsen {event_date.isoformat()} har ugyldig {label} ({val}).",
            )
        ]
    return []


def _validate_class_or_isin(
    share_class: str | None,
    isin: str | None,
    *,
    code: str,
    label: str,
    event_date: date,
    required: bool,
) -> list[Finding]:
    out: list[Finding] = []
    if share_class:
        try:
            validate_share_class_code(share_class)
        except InvalidAksjonaerDataError:
            out.append(
                Finding(
                    severity=Severity.FEIL,
                    code=f"{code}_ugyldig_klasse",
                    message=(
                        f"Hendelsen {event_date.isoformat()} har ugyldig aksjeklassekode "
                        f"({share_class}) for {label}."
                    ),
                )
            )
    if isin:
        try:
            validate_no_isin(isin)
        except InvalidAksjonaerDataError:
            out.append(
                Finding(
                    severity=Severity.FEIL,
                    code=f"{code}_ugyldig_isin",
                    message=(
                        f"Hendelsen {event_date.isoformat()} har ugyldig ISIN ({isin}) "
                        f"for {label}. Skatteetaten krever formatet NO etterfulgt av 10 siffer."
                    ),
                )
            )
    if required and not share_class and not isin:
        out.append(
            Finding(
                severity=Severity.FEIL,
                code=code,
                message=(
                    f"Hendelsen {event_date.isoformat()} mangler aksjeklasse (01 til 13) eller "
                    f"ISIN for {label}."
                ),
            )
        )
    return out


def _is_non_negative_finite(val: Decimal | None) -> bool:
    return val is None or (val.is_finite() and val >= ZERO)


def _validate_event(
    event: ShareEvent,
    *,
    holder_by_id: Mapping[int, Shareholder] | None = None,
) -> list[Finding]:
    """Check one event against Skatteetaten's RF-1086 business rules."""
    findings: list[Finding] = []
    etype = EventType(event.event_type)
    try:
        valid_subtype = validate_event_subtype(etype, event.subtype)
    except InvalidAksjonaerDataError:
        valid_subtype = event.subtype
        findings.append(
            Finding(
                severity=Severity.FEIL,
                code="ugyldig_hendelse_undertype",
                message=(
                    f"Hendelsen {event.event_date.isoformat()} har en ugyldig undertype "
                    f"(«{event.subtype}») for typen «{etype.value}»."
                ),
            )
        )

    if (
        (event.total_shares is not None and event.total_shares < 0)
        or not _is_non_negative_finite(event.par_value_after)
        or not _is_non_negative_finite(event.total_amount)
        or not _is_non_negative_finite(event.premium_amount)
        or not _is_non_negative_finite(event.amount_per_share)
        or any(
            int(line.shares or 0) < 0
            or not _is_non_negative_finite(line.amount)
            or not _is_non_negative_finite(line.paid_in_premium)
            or not _is_non_negative_finite(line.withholding_tax)
            for line in event.lines
        )
    ):
        findings.append(
            Finding(
                severity=Severity.FEIL,
                code="ugyldig_hendelse_belop",
                message=(
                    f"Hendelsen {event.event_date.isoformat()} inneholder negative eller "
                    "ugyldige beløp eller aksjeantall."
                ),
            )
        )
    else:
        from myntos.aksjonaer._bounds import check_event_xsd_bounds

        findings.extend(check_event_xsd_bounds(event))

    if event_requires_positive_line_shares(etype, valid_subtype) and any(
        int(line.shares or 0) < 1 for line in event.lines
    ):
        findings.append(
            Finding(
                severity=Severity.FEIL,
                code="hendelse_linje_mangler_aksjer",
                message=(
                    f"Hendelsen {event.event_date.isoformat()} har en aksjonærlinje uten "
                    "positivt antall aksjer (minst 1 aksje kreves)."
                ),
            )
        )

    details = event_details(event)
    cp_orgnr = _str_detail(details, "counterparty_orgnr")
    cp_isin = _str_detail(details, "counterparty_isin")
    cp_class = _str_detail(details, "counterparty_share_class")
    cp_shares = _int_detail(details, "counterparty_shares")
    cp_par = _dec_detail(details, "counterparty_par_value")
    parent_orgnr = _str_detail(details, "parent_orgnr")
    parent_isin = _str_detail(details, "parent_isin")
    parent_class = _str_detail(details, "parent_share_class")
    parent_shares = _int_detail(details, "parent_shares")
    parent_par = _dec_detail(details, "parent_par_value")

    if etype is EventType.OVERDRAGELSE:
        bought = sum(
            int(line.shares or 0)
            for line in event.lines
            if line.role == EventLineRole.MOTTAKER.value
        )
        sold = sum(
            int(line.shares or 0)
            for line in event.lines
            if line.role == EventLineRole.AVGIVER.value
        )
        if bought <= 0 or sold <= 0 or bought != sold:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="overdragelse_ubalansert",
                    message=(
                        f"Overdragelsen {event.event_date.isoformat()} har {bought} aksjer inn "
                        f"og {sold} aksjer ut. Kjøpt og solgt antall må være likt."
                    ),
                )
            )
        sub = (event.subtype or "salg").strip().casefold()
        in_code, out_code, _ = OVERDRAGELSE_SUBTYPES.get(sub, ("K", "R", "Overdragelse"))
        for line in event.lines:
            code = out_code if line.role == EventLineRole.AVGIVER.value else in_code
            has_fnr = bool(line.counterparty_national_id)
            has_org = bool(line.counterparty_orgnr)
            if has_fnr and has_org:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kontinuitet_begge_id",
                        message=(
                            f"Overdragelsen {event.event_date.isoformat()} har både fødselsnummer "
                            "og org.nr. på motparten. Fyll bare ut ett av feltene."
                        ),
                    )
                )
            if code in CONTINUITY_FNR_REQUIRED and not has_fnr:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kontinuitet_mangler_fnr",
                        message=(
                            f"Overdragelsen {event.event_date.isoformat()} ({code}) krever "
                            "fødselsnummer på avgiver/mottaker."
                        ),
                    )
                )
            elif code in CONTINUITY_ANY_ID_REQUIRED and not (has_fnr or has_org):
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kontinuitet_mangler_id",
                        message=(
                            f"Overdragelsen {event.event_date.isoformat()} ({code}) krever "
                            "enten fødselsnummer eller org.nr. på avgiver/mottaker."
                        ),
                    )
                )

    elif etype is EventType.UTBYTTE:
        total = _q2(event.total_amount or ZERO)
        line_sum = _q2(sum((line.amount or ZERO for line in event.lines), ZERO))
        if total <= ZERO:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="utbytte_null",
                    message=f"Utbyttet {event.event_date.isoformat()} må ha et beløp større enn 0.",
                )
            )
        elif line_sum != total:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="utbytte_sum_ulik",
                    message=(
                        f"Utbyttet {event.event_date.isoformat()} har samlet beløp {total} kr, "
                        f"men summen fordelt på aksjonærene er {line_sum} kr."
                    ),
                )
            )
        for line in event.lines:
            holder = holder_by_id.get(line.shareholder_id) if holder_by_id is not None else None
            if holder is not None and holder.is_own_shares and (line.amount or ZERO) > ZERO:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="utbytte_egne_aksjer",
                        message=(
                            f"Utbyttet {event.event_date.isoformat()} kan ikke tildeles egne "
                            f"aksjer («{holder.name}»). Selskapets egne aksjer gir ikke rett "
                            "til utbytte (aksjeloven § 8-1 / § 9-2)."
                        ),
                    )
                )
            if (line.amount or ZERO) > ZERO and int(line.shares or 0) <= 0:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="utbytte_mangler_aksjer",
                        message=(
                            f"Utbyttet {event.event_date.isoformat()} har utbetalt beløp uten "
                            "antall aksjer på aksjonærlinjen. Skatteetaten krever antall aksjer "
                            "som utbyttet gjelder."
                        ),
                    )
                )
            has_wt_amt = line.withholding_tax is not None
            has_wt_rate = line.withholding_tax_rate is not None
            has_wt_country = bool(line.withholding_tax_country)
            if any((has_wt_amt, has_wt_rate, has_wt_country)) and not all(
                (has_wt_amt, has_wt_rate, has_wt_country)
            ):
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kildeskatt_ufullstendig",
                        message=(
                            f"Utbyttet {event.event_date.isoformat()} mangler kildeskatt i kroner, "
                            "prosent eller landkode. Enten fylles alle tre ut, eller ingen."
                        ),
                    )
                )
            if has_wt_rate and not (0 <= int(line.withholding_tax_rate or 0) <= 100):
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kildeskatt_ugyldig_prosent",
                        message="kildeskatt-prosent må være mellom 0 og 100",
                    )
                )
            if has_wt_country:
                try:
                    validate_country_code(line.withholding_tax_country or "")
                except InvalidAksjonaerDataError:
                    findings.append(
                        Finding(
                            severity=Severity.FEIL,
                            code="kildeskatt_ugyldig_landkode",
                            message="landkode må være to store bokstaver (for eksempel NO)",
                        )
                    )

    elif etype in (EventType.STIFTELSE, EventType.NYEMISJON):
        total_new = int(event.total_shares or 0)
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if total_new <= 0 or alloc != total_new:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="emisjon_aksjer_ulik",
                    message=(
                        f"Hendelsen {event.event_date.isoformat()} har {total_new} nye aksjer, "
                        f"men {alloc} fordelt på aksjonærene."
                    ),
                )
            )

    elif etype is EventType.SPLITT:
        total_new = int(event.total_shares or 0)
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if total_new <= 0 or alloc != total_new:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="splitt_aksjer_ulik",
                    message=(
                        f"Aksjesplitten {event.event_date.isoformat()} har {total_new} nye "
                        f"aksjer, men {alloc} fordelt på aksjonærene."
                    ),
                )
            )

    elif etype is EventType.SPLEIS:
        total_del = int(event.total_shares or 0)
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if total_del <= 0 or alloc != total_del:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="spleis_aksjer_ulik",
                    message=(
                        f"Aksjespleisen {event.event_date.isoformat()} har {total_del} slettede "
                        f"aksjer, men {alloc} fordelt på aksjonærene."
                    ),
                )
            )

    elif etype is EventType.FONDSEMISJON:
        sub = (event.subtype or "nye_aksjer").strip().casefold()
        if sub == "nye_aksjer":
            total_new = int(event.total_shares or 0)
            alloc = sum(int(line.shares or 0) for line in event.lines)
            if total_new <= 0 or alloc != total_new:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="fondsemisjon_aksjer_ulik",
                        message=(
                            f"Fondsemisjonen {event.event_date.isoformat()} har {total_new} nye "
                            f"aksjer, men {alloc} fordelt på aksjonærene."
                        ),
                    )
                )
        elif sub == "okning_palydende":
            total = _q2(event.total_amount or ZERO)
            if total <= ZERO:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="fondsemisjon_belop_null",
                        message=(
                            f"Fondsemisjonen {event.event_date.isoformat()} må ha et beløp "
                            "større enn 0."
                        ),
                    )
                )

    elif etype is EventType.LIKVIDASJON:
        sub = (event.subtype or "L").strip().upper()
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if sub == "L" and event.total_shares is None:
            if alloc <= 0:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="likvidasjon_aksjer_ulik",
                        message=(
                            f"Likvidasjonen {event.event_date.isoformat()} må ha slettede aksjer "
                            "fordelt på aksjonærene."
                        ),
                    )
                )
        else:
            total_del = int(event.total_shares or 0)
            if total_del <= 0 or alloc != total_del:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="likvidasjon_aksjer_ulik",
                        message=(
                            f"Likvidasjonen {event.event_date.isoformat()} har {total_del} "
                            f"slettede aksjer, men {alloc} fordelt på aksjonærene."
                        ),
                    )
                )

    elif etype in (EventType.FUSJON_TILGANG, EventType.FISJON_TILGANG):
        sub = (event.subtype or ("U" if etype is EventType.FUSJON_TILGANG else "I")).strip().upper()
        total_new = int(event.total_shares or 0)
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if total_new <= 0 or alloc != total_new:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="omorganisering_aksjer_ulik",
                    message=(
                        f"Hendelsen {event.event_date.isoformat()} har {total_new} nyutstedte "
                        f"aksjer, men {alloc} fordelt på aksjonærene."
                    ),
                )
            )
        findings.extend(
            _validate_orgnr_field(
                cp_orgnr,
                code="omorganisering_mangler_overdragende_orgnr",
                label="overdragende selskaps org.nr.",
                event_date=event.event_date,
                required=sub in ("I", "U"),
            )
        )
        findings.extend(
            _validate_orgnr_field(
                parent_orgnr,
                code="omorganisering_ugyldig_morselskap_orgnr",
                label="overtakende selskaps org.nr. (konsernfusjon/-fisjon)",
                event_date=event.event_date,
                required=False,
            )
        )
        findings.extend(
            _validate_class_or_isin(
                cp_class,
                cp_isin,
                code="omorganisering_mangler_overdragende_klasse",
                label="overdragende selskap",
                event_date=event.event_date,
                required=bool(cp_orgnr),
            )
        )
        if cp_orgnr and cp_par is None:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="omorganisering_mangler_overdragende_palydende",
                    message=(
                        f"Hendelsen {event.event_date.isoformat()} mangler overdragende selskaps "
                        "pålydende per aksje (påkrevd i post 24 når org.nr. er oppgitt)."
                    ),
                )
            )

    elif etype in (EventType.FUSJON_AVGANG, EventType.FISJON_AVGANG):
        sub = (event.subtype or ("U" if etype is EventType.FUSJON_AVGANG else "I")).strip().upper()
        total_del = int(event.total_shares or 0)
        alloc = sum(int(line.shares or 0) for line in event.lines)
        if total_del <= 0 or alloc != total_del:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="omorganisering_slettede_aksjer_ulik",
                    message=(
                        f"Hendelsen {event.event_date.isoformat()} har {total_del} slettede "
                        f"aksjer, men {alloc} fordelt på aksjonærene."
                    ),
                )
            )
        findings.extend(
            _validate_orgnr_field(
                cp_orgnr,
                code="omorganisering_mangler_overtakende_orgnr",
                label="overtakende selskaps org.nr.",
                event_date=event.event_date,
                required=sub in ("I", "U") or bool(parent_orgnr),
            )
        )
        findings.extend(
            _validate_orgnr_field(
                parent_orgnr,
                code="omorganisering_ugyldig_morselskap_orgnr",
                label="overtakende morselskaps org.nr.",
                event_date=event.event_date,
                required=False,
            )
        )
        if parent_orgnr:
            # Trekantfusjon / trekantfisjon: Skatteetaten forbids filling both subsidiary
            # and parent vederlagsaksjer fields in Post 12 simultaneously.
            if any((cp_isin, cp_class, cp_shares is not None, cp_par is not None)):
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="trekant_doble_vederlagsfelt",
                        message=(
                            f"Ved trekantfusjon/-fisjon ({event.event_date.isoformat()}) skal "
                            "aksjeklasse, ISIN, antall og pålydende på vederlagsaksjer bare "
                            "fylles ut for overtakende morselskap, ikke begge selskaper."
                        ),
                    )
                )
            findings.extend(
                _validate_class_or_isin(
                    parent_class,
                    parent_isin,
                    code="trekant_mangler_morselskap_klasse",
                    label="overtakende morselskap",
                    event_date=event.event_date,
                    required=True,
                )
            )
            if parent_par is None:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="trekant_mangler_vederlag_palydende",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} mangler pålydende per "
                            "vederlagsaksje i overtakende morselskap."
                        ),
                    )
                )
        elif cp_orgnr:
            findings.extend(
                _validate_class_or_isin(
                    cp_class,
                    cp_isin,
                    code="omorganisering_mangler_overtakende_klasse",
                    label="overtakende selskap",
                    event_date=event.event_date,
                    required=True,
                )
            )
            if cp_par is None:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="omorganisering_mangler_vederlag_palydende",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} mangler pålydende per "
                            "vederlagsaksje i overtakende selskap."
                        ),
                    )
                )

    elif etype is EventType.UTFISJONERING_PALYDENDE:
        sub = (event.subtype or "IR").strip().upper()
        amt = _q2(event.total_amount or ZERO)
        if amt <= ZERO:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="utfisjonering_belop_null",
                    message=(
                        f"Utfisjoneringen {event.event_date.isoformat()} må ha en nedsettelse "
                        "av aksjekapital større enn 0."
                    ),
                )
            )
        findings.extend(
            _validate_orgnr_field(
                cp_orgnr,
                code="utfisjonering_mangler_overtakende_orgnr",
                label="overtakende selskaps org.nr.",
                event_date=event.event_date,
                required=(sub != "IRO") or bool(parent_orgnr),
            )
        )
        findings.extend(
            _validate_orgnr_field(
                parent_orgnr,
                code="utfisjonering_ugyldig_morselskap_orgnr",
                label="overtakende morselskaps org.nr.",
                event_date=event.event_date,
                required=False,
            )
        )
        if parent_orgnr:
            if any((cp_isin, cp_class, cp_shares is not None, cp_par is not None)):
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="trekantfisjon_doble_vederlagsfelt",
                        message=(
                            f"Ved trekantfisjon ({event.event_date.isoformat()}) kan ISIN, "
                            "aksjeklasse, vederlagsaksjer og pålydende bare fylles ut for "
                            "overtakende morselskap."
                        ),
                    )
                )
            findings.extend(
                _validate_class_or_isin(
                    parent_class,
                    parent_isin,
                    code="trekantfisjon_mangler_morselskap_klasse",
                    label="overtakende morselskap",
                    event_date=event.event_date,
                    required=True,
                )
            )
            if parent_shares and parent_shares > 0 and parent_par is None:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="trekantfisjon_mangler_vederlag_palydende",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} har vederlagsaksjer i "
                            "morselskapet uten pålydende per vederlagsaksje."
                        ),
                    )
                )
        elif cp_orgnr:
            findings.extend(
                _validate_class_or_isin(
                    cp_class,
                    cp_isin,
                    code="utfisjonering_mangler_overtakende_klasse",
                    label="overtakende selskap",
                    event_date=event.event_date,
                    required=True,
                )
            )
            if cp_shares and cp_shares > 0 and cp_par is None:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="utfisjonering_mangler_vederlag_palydende",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} har vederlagsaksjer uten "
                            "pålydende per vederlagsaksje."
                        ),
                    )
                )
        if event.lines:
            line_sum = _q2(sum((line.amount or ZERO for line in event.lines), ZERO))
            if line_sum != amt:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="utfisjonering_sum_ulik",
                        message=(
                            f"Utfisjoneringen {event.event_date.isoformat()} har nedsettelse "
                            f"{amt} kr, men summen på aksjonærlinjene er {line_sum} kr."
                        ),
                    )
                )
            p30_org = parent_orgnr or cp_orgnr
            if not p30_org:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="utfisjonering_post30_mangler_orgnr",
                        message=(
                            f"Post 30 på aksjonærnivå ({event.event_date.isoformat()}) krever "
                            "overtakende selskaps (eller morselskaps) org.nr."
                        ),
                    )
                )

    elif etype is EventType.KAPITALFORHOYELSE_PALYDENDE:
        sub = (event.subtype or "6").strip()
        total = _q2(event.total_amount or ZERO)
        line_sum = _q2(sum((line.amount or ZERO for line in event.lines), ZERO))
        if total <= ZERO:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalforhoyelse_belop_null",
                    message=(
                        f"Kapitalforhøyelsen {event.event_date.isoformat()} må ha et beløp "
                        "større enn 0."
                    ),
                )
            )
        elif line_sum != total:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalforhoyelse_sum_ulik",
                    message=(
                        f"Kapitalforhøyelsen {event.event_date.isoformat()} har samlet beløp "
                        f"{total} kr, men summen på aksjonærlinjene er {line_sum} kr."
                    ),
                )
            )
        prem_total = (
            _q2(event.premium_amount)
            if event.premium_amount is not None and event.premium_amount.is_finite()
            else ZERO
        )
        prem_sum = _q2(
            sum(
                (
                    line.paid_in_premium
                    for line in event.lines
                    if line.paid_in_premium is not None and line.paid_in_premium.is_finite()
                ),
                ZERO,
            )
        )
        if (prem_total > ZERO or prem_sum > ZERO) and prem_sum != prem_total:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalforhoyelse_overkurs_sum_ulik",
                    message=(
                        f"Kapitalforhøyelsen {event.event_date.isoformat()} har samlet "
                        f"overkurs {prem_total} kr, men summen på aksjonærlinjene er "
                        f"{prem_sum} kr."
                    ),
                )
            )
        if sub in ("8", "9", "11"):
            findings.extend(
                _validate_orgnr_field(
                    cp_orgnr,
                    code="palydende_okning_mangler_overdragende_orgnr",
                    label="overdragende selskaps org.nr.",
                    event_date=event.event_date,
                    required=True,
                )
            )
            findings.extend(
                _validate_class_or_isin(
                    cp_class,
                    cp_isin,
                    code="palydende_okning_mangler_overdragende_klasse",
                    label="overdragende selskap",
                    event_date=event.event_date,
                    required=True,
                )
            )

    elif etype is EventType.KAPITALNEDSETTELSE:
        sub = (event.subtype or "utbetaling").strip().casefold()
        total = _q2(event.total_amount or ZERO)
        if total <= ZERO:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalnedsettelse_belop_null",
                    message=(
                        f"Kapitalnedsettelsen {event.event_date.isoformat()} må ha et beløp "
                        "større enn 0."
                    ),
                )
            )
        elif sub in ("utbetaling", "overkurs"):
            line_sum = _q2(sum((line.amount or ZERO for line in event.lines), ZERO))
            if line_sum != total:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="kapitalnedsettelse_sum_ulik",
                        message=(
                            f"Kapitalnedsettelsen {event.event_date.isoformat()} har samlet beløp "
                            f"{total} kr, men summen på aksjonærlinjene er {line_sum} kr."
                        ),
                    )
                )

    elif etype is EventType.KLASSEENDRING:
        sub = (event.subtype or "SD_INN").strip().upper()
        findings.extend(
            _validate_class_or_isin(
                cp_class,
                cp_isin,
                code="klasseendring_mangler_klasse_eller_isin",
                label="sammenslåing/deling eller korrigering av aksjeklasse",
                event_date=event.event_date,
                required=True,
            )
        )
        if sub in ("SD_INN", "SD_UT"):
            total_qty = int(event.total_shares or 0)
            alloc = sum(int(line.shares or 0) for line in event.lines)
            if total_qty <= 0 or alloc != total_qty:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="klasseendring_aksjer_ulik",
                        message=(
                            f"Aksjeklasseendringen {event.event_date.isoformat()} har {total_qty} "
                            f"aksjer, men {alloc} fordelt på aksjonærene."
                        ),
                    )
                )

    elif etype is EventType.TILBAKEBETALING_KAPITAL:
        total = _q2(event.total_amount or ZERO)
        line_sum = _q2(sum((line.amount or ZERO for line in event.lines), ZERO))
        if total <= ZERO:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="tilbakebetaling_null",
                    message=(
                        f"Tilbakebetalingen av innbetalt kapital {event.event_date.isoformat()} "
                        "må ha et beløp større enn 0."
                    ),
                )
            )
        elif line_sum != total:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="tilbakebetaling_sum_ulik",
                    message=(
                        f"Tilbakebetalingen {event.event_date.isoformat()} har samlet beløp "
                        f"{total} kr, men summen på aksjonærene er {line_sum} kr."
                    ),
                )
            )

    return findings
