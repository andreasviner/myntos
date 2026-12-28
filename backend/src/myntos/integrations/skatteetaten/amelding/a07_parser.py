"""JSON and XXE-hardened XML parsers for Skatteetaten A07 reconciliation reports."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any
from xml.etree import ElementTree as ET
from xml.parsers import expat

from myntos.core.xml_safe import DeclarationRefusedError, local_name, parse_xml_bytes
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

from .types import (
    _VALID_AGA_ZONES,
    _VALID_EMPLOYMENT_TYPES,
    _XML_LIST_TAGS,
    _YEAR_MONTH_RE,
    MAX_A07_FILE_BYTES,
    A07DetailedReport,
    A07ImportedEmployment,
    A07ImportedRecipient,
    A07MonthlyRow,
    A07Report,
    SkatteetatenAmeldingError,
    _clean_orgnr,
    _dec,
)


def _parse_a07_aga_block(aga: dict[str, Any]) -> tuple[Decimal, Decimal]:
    """Extract ``(aga_basis, computed_aga)`` from an A07 ``Arbeidsgiveravgift`` object."""
    basis = ZERO
    computed_aga = ZERO
    for key in ("loennOgGodtgjoerelse", "tilskuddOgPremieTilPensjon"):
        rows = aga.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            grunnlag = _dec(row.get("avgiftsgrunnlagBeloep"))
            sats = _dec(row.get("prosentsatsForAvgiftsberegning"))
            basis += grunnlag
            computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))

    utenl = aga.get("utenlandskeMedSaerskiltProsentsats")
    if isinstance(utenl, dict):
        grunnlag = _dec(utenl.get("avgiftsgrunnlagBeloep"))
        sats = _dec(utenl.get("prosentsatsForAvgiftsberegning"))
        basis += grunnlag
        computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))

    fradrag_sone = aga.get("fradragIGrunnlagetForSone")
    if isinstance(fradrag_sone, list):
        for row in fradrag_sone:
            if not isinstance(row, dict):
                continue
            fradrag = abs(_dec(row.get("avgiftsfradragBeloep")))
            sats = _dec(row.get("prosentsatsForAvgiftsberegning"))
            basis -= fradrag
            computed_aga -= (fradrag * sats / Decimal("100")).quantize(Decimal("0.01"))

    fradrag_utenl = aga.get("fradragIGrunnlagetForUtenlandsk")
    if isinstance(fradrag_utenl, dict):
        fradrag = abs(_dec(fradrag_utenl.get("avgiftsfradragBeloep")))
        sats = _dec(fradrag_utenl.get("prosentsatsForAvgiftsberegning"))
        basis -= fradrag
        computed_aga -= (fradrag * sats / Decimal("100")).quantize(Decimal("0.01"))

    if basis == ZERO and aga.get("samletGrunnlagUnderOpplysningsplikt") is not None:
        basis = _dec(aga.get("samletGrunnlagUnderOpplysningsplikt"))

    return basis.quantize(Decimal("0.01")), computed_aga.quantize(Decimal("0.01"))


def _parse_a07_report(body: dict[str, Any], *, reference: str | None) -> A07Report:
    """Parse Skatteetaten's ``A07AOrdningenAvstemmingsinformasjon`` payload into totals.

    Preserves strict ``Decimal`` arithmetic and strips all identifying fields
    (company/sender names, orgnrs, employee data) from ``raw``.
    """
    mottatt = body.get("mottatt")
    if not isinstance(mottatt, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07): mangler «mottatt»-feltet.",
            status_code=200,
        )

    oppgave = mottatt.get("oppgave")
    oppgave_dict: dict[str, Any] = oppgave if isinstance(oppgave, dict) else {}
    betaling = oppgave_dict.get("betalingsinformasjon")
    betaling_dict: dict[str, Any] = betaling if isinstance(betaling, dict) else {}

    # Prefer Skatteetaten's pre-aggregated ``oppsummerteVirksomheter`` across all
    # underenheter; fall back to summing individual ``virksomhet`` entries only
    # when ``oppsummerteVirksomheter`` is absent (never double-count both).
    oppsummert = oppgave_dict.get("oppsummerteVirksomheter")
    units: list[dict[str, Any]] = []
    if isinstance(oppsummert, dict):
        units = [oppsummert]
    else:
        raw_virksomheter = oppgave_dict.get("virksomhet")
        if isinstance(raw_virksomheter, list):
            units = [v for v in raw_virksomheter if isinstance(v, dict)]

    sum_gross = ZERO
    sum_tax_from_units = ZERO
    sum_aga_basis = ZERO
    computed_aga = ZERO

    for unit in units:
        raw_inntekter = unit.get("inntekt")
        if isinstance(raw_inntekter, list):
            for item in raw_inntekter:
                if not isinstance(item, dict):
                    continue
                # Include salary/wage incomes (``loennsinntekt``) or untyped entries;
                # skip non-employer public/pension/business benefit subtypes if present.
                has_other_subtype = any(
                    item.get(k) is not None
                    for k in ("ytelseFraOffentlige", "pensjonEllerTrygd", "naeringsinntekt")
                )
                if item.get("loennsinntekt") is not None or not has_other_subtype:
                    sum_gross += _dec(item.get("beloep"))

        raw_trekk = unit.get("forskuddstrekk")
        if isinstance(raw_trekk, list):
            for item in raw_trekk:
                if not isinstance(item, dict):
                    continue
                sum_tax_from_units += _dec(item.get("beloep"))

        raw_aga = unit.get("arbeidsgiveravgift")
        if isinstance(raw_aga, dict):
            unit_basis, unit_aga = _parse_a07_aga_block(raw_aga)
            sum_aga_basis += unit_basis
            computed_aga += unit_aga

    # Skatteetaten reports forskuddstrekk as negative in A-melding; normalise to
    # positive withheld tax magnitude so it matches account 2600 credit directly.
    betaling_tax = _sum_forskuddstrekk_from_block(betaling_dict)
    sum_tax = betaling_tax if betaling_tax is not None else abs(sum_tax_from_units)

    if betaling_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(betaling_dict.get("sumArbeidsgiveravgift"))
    else:
        sum_aga = computed_aga

    # Build zero-PII monthly summary from active (non-replaced, non-rejected) submissions.
    months = _parse_a07_months(mottatt)

    safe_raw: dict[str, Any] = {
        "avstemmingsreferanse": reference,
        "avstemmingstidspunkt": str(mottatt.get("avstemmingstidspunkt") or "").strip() or None,
        "fom_kalendermaaned": str(mottatt.get("fomKalendermaaned") or "").strip() or None,
        "tom_kalendermaaned": str(mottatt.get("tomKalendermaaned") or "").strip() or None,
        "maaneder": [
            {
                "periode": m.period,
                "sum_gross": f"{m.gross:.2f}",
                "sum_forskuddstrekk": f"{m.forskuddstrekk:.2f}",
                "sum_aga": f"{m.aga:.2f}",
                "sum_aga_basis": f"{m.aga_basis:.2f}",
            }
            for m in months
        ],
    }
    return A07Report(
        reference=reference,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_tax.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        months=tuple(months),
        raw=safe_raw,
    )


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _sum_forskuddstrekk_from_block(block: dict[str, Any]) -> Decimal | None:
    """Extract positive withholding-tax total from ``sumForskuddstrekk`` or 2026 per-payday list."""
    if block.get("sumForskuddstrekk") is not None:
        return abs(_dec(block.get("sumForskuddstrekk")))
    per_payday = _as_dict_list(block.get("sumForskuddstrekkPerLoennsutbetalingsdato"))
    if per_payday:
        return abs(sum((_dec(row.get("beloep")) for row in per_payday), ZERO))
    return None


def _parse_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "ja"}:
        return True
    if text in {"false", "0", "no", "nei"}:
        return False
    return default


def _parse_year_month(value: Any) -> tuple[int, int] | None:
    if value is None:
        return None
    m = _YEAR_MONTH_RE.match(str(value).strip())
    if not m:
        return None
    yr = int(m.group(1))
    mo = int(m.group(2))
    if 2000 <= yr <= 2100 and 1 <= mo <= 12:
        return yr, mo
    return None


def _clean_aga_zone(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    return cleaned if cleaned in _VALID_AGA_ZONES else None


def _parse_a07_aga_block_detailed(aga: dict[str, Any]) -> tuple[Decimal, Decimal, str | None]:
    """Extract ``(aga_basis, computed_aga, first_zone)`` from A07 or A02 AGA blocks."""
    basis, computed_aga = _parse_a07_aga_block(aga)
    first_zone: str | None = None

    for key in ("loennOgGodtgjoerelse", "tilskuddOgPremieTilPensjon"):
        for row in _as_dict_list(aga.get(key)):
            if first_zone is None:
                first_zone = _clean_aga_zone(row.get("sone"))

    # A02-style XML exports carry <avgiftPerSone> / <refusjonArbeidsgiveravgift>.
    avgift_per_sone = _as_dict_list(aga.get("avgiftPerSone"))
    if avgift_per_sone and basis == ZERO and computed_aga == ZERO:
        for row in avgift_per_sone:
            if first_zone is None:
                first_zone = _clean_aga_zone(row.get("sone"))
            grunnlag = _dec(row.get("avgiftsgrunnlag"))
            basis += grunnlag
            if row.get("beregnetAvgift") is not None:
                computed_aga += _dec(row.get("beregnetAvgift"))
            else:
                sats = _dec(row.get("prosentsats"))
                computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))
        for ref_row in _as_dict_list(aga.get("refusjonArbeidsgiveravgift")):
            basis -= abs(_dec(ref_row.get("avgiftsgrunnlag")))
            computed_aga -= abs(_dec(ref_row.get("refundertAvgift")))

    return basis.quantize(Decimal("0.01")), computed_aga.quantize(Decimal("0.01")), first_zone


def _extract_innsendinger(opplysningspliktig_obj: Any) -> list[dict[str, Any]]:
    """Normalise both JSON lists and XML wrapper/repeated ``innsendinger`` nodes."""
    if not isinstance(opplysningspliktig_obj, dict):
        return []
    raw_subs = opplysningspliktig_obj.get("innsendinger")
    out: list[dict[str, Any]] = []
    for entry in _as_dict_list(raw_subs):
        nested = entry.get("innsending")
        if nested is not None:
            out.extend(_as_dict_list(nested))
        else:
            out.append(entry)
    return out


def _parse_a07_months(mottatt: dict[str, Any]) -> list[A07MonthlyRow]:
    """Build zero-PII monthly summary from active (non-replaced, non-rejected) submissions."""
    raw_subs = _extract_innsendinger(mottatt.get("opplysningspliktig"))
    if not raw_subs:
        return []

    replaced_ids = {
        str(sub["erstatterMeldingsId"]).strip()
        for sub in raw_subs
        if sub.get("erstatterMeldingsId")
    }
    by_period: dict[str, tuple[Decimal, Decimal]] = {}
    latest_msg_id_by_period: dict[str, str] = {}
    for sub in raw_subs:
        msg_id = str(sub.get("meldingsId") or "").strip()
        if msg_id and msg_id in replaced_ids:
            continue
        sub_status = str(sub.get("status") or "").strip().lower()
        if sub_status in {"avvist", "feilet", "rejected", "error"}:
            continue
        period_label = str(sub.get("kalendermaaned") or "").strip()
        if not period_label:
            continue
        if msg_id:
            latest_msg_id_by_period[period_label] = msg_id
        # Zero-salary A-meldinger (active employments only) may omit the totals
        # block; still record the confirmed calendar month with 0.00 kr.
        tot = sub.get("mottattAvgiftOgTrekkTotalt")
        tot_dict = tot if isinstance(tot, dict) else {}
        prev_tax, prev_aga = by_period.get(period_label, (ZERO, ZERO))
        month_tax = _sum_forskuddstrekk_from_block(tot_dict)
        by_period[period_label] = (
            prev_tax + (month_tax if month_tax is not None else ZERO),
            prev_aga + _dec(tot_dict.get("sumArbeidsgiveravgift")),
        )

    return [
        A07MonthlyRow(
            period=period_label,
            gross=ZERO,
            forskuddstrekk=m_tax.quantize(Decimal("0.01")),
            aga=m_aga.quantize(Decimal("0.01")),
            aga_basis=ZERO,
            meldings_id=latest_msg_id_by_period.get(period_label),
        )
        for period_label, (m_tax, m_aga) in sorted(by_period.items())
    ]


def _extract_recipient_name(item: dict[str, Any]) -> str | None:
    raw_direct = item.get("navn")
    if isinstance(raw_direct, str) and raw_direct.strip():
        return raw_direct.strip()[:255]
    ident = item.get("identifiserendeInformasjon")
    if isinstance(ident, dict):
        raw_ident_name = ident.get("navn")
        if isinstance(raw_ident_name, str) and raw_ident_name.strip():
            return raw_ident_name.strip()[:255]
        first = str(ident.get("fornavn") or "").strip()
        last = str(ident.get("etternavn") or "").strip()
        combined = " ".join(part for part in (first, last) if part)
        if combined:
            return combined[:255]
    first = str(item.get("fornavn") or "").strip()
    last = str(item.get("etternavn") or "").strip()
    combined = " ".join(part for part in (first, last) if part)
    return combined[:255] if combined else None


def _parse_employment(raw: dict[str, Any]) -> A07ImportedEmployment:
    af_id = str(raw.get("arbeidsforholdId") or raw.get("arbeidsforholdID") or "").strip()[:64]
    raw_type = str(raw.get("typeArbeidsforhold") or "").strip()
    employment_type = raw_type if raw_type in _VALID_EMPLOYMENT_TYPES else "ordinaertArbeidsforhold"
    start_dt = _parse_date(raw.get("startdato"))
    end_dt = _parse_date(raw.get("sluttdato"))
    end_reason = str(raw.get("aarsakTilSluttdato") or "").strip()[:64] or None

    raw_occ = str(raw.get("yrke") or "").strip()
    occ_digits = re.sub(r"\s+", "", raw_occ)
    occupation_code = occ_digits if len(occ_digits) == 7 and occ_digits.isdigit() else None

    raw_fte = raw.get("stillingsprosent")
    if raw_fte is not None and str(raw_fte).strip() != "":
        parsed_fte = _dec(raw_fte)
        fte_percent = parsed_fte if ZERO <= parsed_fte <= Decimal("100.00") else Decimal("100.00")
    else:
        fte_percent = Decimal("100.00")

    raw_hours = raw.get("antallTimerPerUkeSomEnFullStillingTilsvarer")
    if raw_hours is None:
        raw_hours = raw.get("antallTimerPrUkeSomEnFullStillingTilsvarer")
    if raw_hours is None:
        raw_hours = raw.get("antallTimerPrUke")
    if raw_hours is not None and str(raw_hours).strip() != "":
        parsed_hours = _dec(raw_hours)
        hours_per_week = (
            parsed_hours if ZERO < parsed_hours <= Decimal("168.00") else Decimal("37.50")
        )
    else:
        hours_per_week = Decimal("37.50")

    remuneration = str(raw.get("avloenningstype") or "fastloenn").strip()[:32] or "fastloenn"
    working_scheme = str(raw.get("arbeidstidsordning") or "ikkeSkift").strip()[:32] or "ikkeSkift"

    return A07ImportedEmployment(
        arbeidsforhold_id=af_id,
        employment_type=employment_type,
        start_date=start_dt,
        end_date=end_dt,
        end_reason=end_reason,
        occupation_code=occupation_code,
        fte_percent=fte_percent.quantize(Decimal("0.01")),
        hours_per_week=hours_per_week.quantize(Decimal("0.01")),
        remuneration_type=remuneration,
        working_time_scheme=working_scheme,
    )


def _merge_employment(
    prev: A07ImportedEmployment, newer: A07ImportedEmployment
) -> A07ImportedEmployment:
    """Merge duplicate records of the same ``arbeidsforhold_id``, keeping the richest data."""
    return A07ImportedEmployment(
        arbeidsforhold_id=prev.arbeidsforhold_id or newer.arbeidsforhold_id,
        employment_type=newer.employment_type or prev.employment_type,
        start_date=prev.start_date or newer.start_date,
        end_date=newer.end_date or prev.end_date,
        end_reason=newer.end_reason or prev.end_reason,
        occupation_code=newer.occupation_code or prev.occupation_code,
        fte_percent=newer.fte_percent,
        hours_per_week=newer.hours_per_week,
        remuneration_type=newer.remuneration_type or prev.remuneration_type,
        working_time_scheme=newer.working_time_scheme or prev.working_time_scheme,
    )


def _is_wage_income_item(item: dict[str, Any]) -> bool:
    has_other_subtype = any(
        item.get(k) is not None
        for k in ("ytelseFraOffentlige", "pensjonEllerTrygd", "naeringsinntekt")
    )
    return item.get("loennsinntekt") is not None or not has_other_subtype


def _parse_recipient_incomes(item: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return ``(gross_total, feriepenger_basis, forskuddstrekk_signed, otp_amount)``."""
    gross = ZERO
    fp_basis = ZERO
    for inc in _as_dict_list(item.get("inntekt")):
        if not _is_wage_income_item(inc):
            continue
        amt = _dec(inc.get("beloep"))
        gross += amt
        if _parse_bool(inc.get("inngaarIGrunnlagForFeriepenger"), default=False):
            fp_basis += amt

    raw_tax = ZERO
    for trekk in _as_dict_list(item.get("forskuddstrekk")):
        raw_tax += _dec(trekk.get("beloep"))

    otp = ZERO
    for otp_key in ("otp", "tilskuddTilPensjon", "premieTilPensjonsordning"):
        raw_otp = item.get(otp_key)
        if isinstance(raw_otp, dict):
            otp += abs(_dec(raw_otp.get("beloep")))
        elif isinstance(raw_otp, list):
            for entry in raw_otp:
                if isinstance(entry, dict):
                    otp += abs(_dec(entry.get("beloep")))
                else:
                    otp += abs(_dec(entry))
        elif raw_otp is not None:
            otp += abs(_dec(raw_otp))

    return (
        gross.quantize(Decimal("0.01")),
        fp_basis.quantize(Decimal("0.01")),
        raw_tax.quantize(Decimal("0.01")),
        otp.quantize(Decimal("0.01")),
    )


def parse_a07_detailed_json(
    body: dict[str, Any], *, reference: str | None = None
) -> A07DetailedReport:
    """Parse Skatteetaten's ``A07AOrdningenAvstemmingsinformasjon`` JSON with recipients.

    Extracts ``opplysningspliktig_orgnr``, ``virksomhet_orgnr``, ``aga_zone``,
    period bounds, company totals (without double-counting ``oppsummerteVirksomheter``
    and per-``virksomhet`` entries), per-employee ``inntektsmottaker`` records, and a
    strictly zero-PII ``safe_raw`` snapshot.
    """
    mottatt_raw = body.get("mottatt")
    if isinstance(mottatt_raw, dict):
        mottatt = mottatt_raw
    elif isinstance(body.get("Leveranse"), dict):
        mottatt = body["Leveranse"]
    elif isinstance(body.get("leveranse"), dict):
        mottatt = body["leveranse"]
    elif isinstance(body.get("oppgave"), dict):
        mottatt = body
    else:
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07): mangler «mottatt»-feltet.",
            status_code=200,
        )

    opplysningspliktig_obj = mottatt.get("opplysningspliktig")
    opplysningspliktig_orgnr = (
        _clean_orgnr(opplysningspliktig_obj.get("norskIdentifikator"))
        if isinstance(opplysningspliktig_obj, dict)
        else None
    )

    oppgave = mottatt.get("oppgave")
    oppgave_dict: dict[str, Any] = oppgave if isinstance(oppgave, dict) else {}
    betaling = oppgave_dict.get("betalingsinformasjon")
    betaling_dict: dict[str, Any] = betaling if isinstance(betaling, dict) else {}
    oppsummering = oppgave_dict.get("oppsummering")
    oppsummering_dict: dict[str, Any] = oppsummering if isinstance(oppsummering, dict) else {}

    oppsummert = oppgave_dict.get("oppsummerteVirksomheter")
    virksomheter = _as_dict_list(oppgave_dict.get("virksomhet"))

    virksomhet_orgnr: str | None = None
    for v in virksomheter:
        org = _clean_orgnr(v.get("norskIdentifikator"))
        if org is not None:
            virksomhet_orgnr = org
            break

    # Collect per-employee records from virksomhet[] (falling back to oppsummerteVirksomheter
    # or oppgave if no virksomhet carries inntektsmottaker[]). Merge duplicates by fnr.
    raw_recipients: list[dict[str, Any]] = []
    for v in virksomheter:
        raw_recipients.extend(_as_dict_list(v.get("inntektsmottaker")))
    if not raw_recipients and isinstance(oppsummert, dict):
        raw_recipients.extend(_as_dict_list(oppsummert.get("inntektsmottaker")))
    if not raw_recipients:
        raw_recipients.extend(_as_dict_list(oppgave_dict.get("inntektsmottaker")))

    rec_order: list[str] = []
    rec_names: dict[str, str | None] = {}
    rec_employments: dict[str, list[A07ImportedEmployment]] = {}
    rec_af_index: dict[str, dict[str, int]] = {}
    rec_totals: dict[str, list[Decimal]] = {}  # [gross, fp_basis, tax, otp]

    for raw_rec in raw_recipients:
        raw_fnr = str(raw_rec.get("norskIdentifikator") or "").replace(" ", "").replace("-", "")
        raw_fnr = raw_fnr.strip()
        if not raw_fnr:
            continue
        if raw_fnr not in rec_totals:
            rec_order.append(raw_fnr)
            rec_names[raw_fnr] = None
            rec_employments[raw_fnr] = []
            rec_af_index[raw_fnr] = {}
            rec_totals[raw_fnr] = [ZERO, ZERO, ZERO, ZERO]

        name = _extract_recipient_name(raw_rec)
        if name and not rec_names[raw_fnr]:
            rec_names[raw_fnr] = name

        for raw_af in _as_dict_list(raw_rec.get("arbeidsforhold")):
            parsed_af = _parse_employment(raw_af)
            if parsed_af.arbeidsforhold_id and parsed_af.arbeidsforhold_id in rec_af_index[raw_fnr]:
                idx = rec_af_index[raw_fnr][parsed_af.arbeidsforhold_id]
                rec_employments[raw_fnr][idx] = _merge_employment(
                    rec_employments[raw_fnr][idx], parsed_af
                )
            else:
                if parsed_af.arbeidsforhold_id:
                    rec_af_index[raw_fnr][parsed_af.arbeidsforhold_id] = len(
                        rec_employments[raw_fnr]
                    )
                rec_employments[raw_fnr].append(parsed_af)

        gross, fp_basis, tax_signed, otp = _parse_recipient_incomes(raw_rec)
        rec_totals[raw_fnr][0] += gross
        rec_totals[raw_fnr][1] += fp_basis
        rec_totals[raw_fnr][2] += tax_signed
        rec_totals[raw_fnr][3] += otp

    recipients = tuple(
        A07ImportedRecipient(
            fnr=fnr,
            full_name=rec_names[fnr],
            employments=tuple(rec_employments[fnr]),
            gross_total=rec_totals[fnr][0].quantize(Decimal("0.01")),
            feriepenger_basis=rec_totals[fnr][1].quantize(Decimal("0.01")),
            forskuddstrekk=abs(rec_totals[fnr][2]).quantize(Decimal("0.01")),
            otp_amount=rec_totals[fnr][3].quantize(Decimal("0.01")),
        )
        for fnr in rec_order
    )

    # Aggregate company totals without double-counting oppsummerteVirksomheter vs virksomhet[].
    summary_units: list[dict[str, Any]] = (
        [oppsummert] if isinstance(oppsummert, dict) else virksomheter
    )
    sum_gross = ZERO
    sum_tax_from_units = ZERO
    sum_aga_basis = ZERO
    computed_aga = ZERO
    aga_zone: str | None = None

    for unit in summary_units:
        unit_inntekter = _as_dict_list(unit.get("inntekt"))
        if unit_inntekter:
            for item in unit_inntekter:
                if _is_wage_income_item(item):
                    sum_gross += _dec(item.get("beloep"))
        else:
            for rec in _as_dict_list(unit.get("inntektsmottaker")):
                rec_gross, _, _, _ = _parse_recipient_incomes(rec)
                sum_gross += rec_gross

        unit_trekk = _as_dict_list(unit.get("forskuddstrekk"))
        if unit_trekk:
            for item in unit_trekk:
                sum_tax_from_units += _dec(item.get("beloep"))
        else:
            for rec in _as_dict_list(unit.get("inntektsmottaker")):
                for trekk in _as_dict_list(rec.get("forskuddstrekk")):
                    sum_tax_from_units += _dec(trekk.get("beloep"))

        raw_aga = unit.get("arbeidsgiveravgift")
        if isinstance(raw_aga, dict):
            u_basis, u_aga, u_zone = _parse_a07_aga_block_detailed(raw_aga)
            sum_aga_basis += u_basis
            computed_aga += u_aga
            if aga_zone is None and u_zone is not None:
                aga_zone = u_zone

    # Check oppgave-level arbeidsgiveravgift (e.g. A02-style XML) if units had none.
    oppgave_aga = oppgave_dict.get("arbeidsgiveravgift")
    if isinstance(oppgave_aga, dict) and (
        (sum_aga_basis == ZERO and computed_aga == ZERO) or aga_zone is None
    ):
        o_basis, o_aga, o_zone = _parse_a07_aga_block_detailed(oppgave_aga)
        if sum_aga_basis == ZERO and computed_aga == ZERO:
            sum_aga_basis = o_basis
            computed_aga = o_aga
        if aga_zone is None and o_zone is not None:
            aga_zone = o_zone

    # If oppsummerteVirksomheter didn't report a zone, inspect individual virksomhet blocks.
    if aga_zone is None and isinstance(oppsummert, dict):
        for v in virksomheter:
            raw_v_aga = v.get("arbeidsgiveravgift")
            if isinstance(raw_v_aga, dict):
                _, _, v_zone = _parse_a07_aga_block_detailed(raw_v_aga)
                if v_zone is not None:
                    aga_zone = v_zone
                    break

    if sum_gross == ZERO:
        if oppsummering_dict.get("sumLoenn") is not None:
            sum_gross = _dec(oppsummering_dict.get("sumLoenn"))
        elif recipients:
            sum_gross = sum((r.gross_total for r in recipients), ZERO)

    betaling_tax = _sum_forskuddstrekk_from_block(betaling_dict)
    if betaling_tax is not None:
        sum_tax = betaling_tax
    elif oppsummering_dict.get("sumForskuddstrekk") is not None:
        sum_tax = abs(_dec(oppsummering_dict.get("sumForskuddstrekk")))
    elif sum_tax_from_units != ZERO:
        sum_tax = abs(sum_tax_from_units)
    else:
        sum_tax = sum((r.forskuddstrekk for r in recipients), ZERO)

    if betaling_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(betaling_dict.get("sumArbeidsgiveravgift"))
    elif oppsummering_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(oppsummering_dict.get("sumArbeidsgiveravgift"))
    else:
        sum_aga = computed_aga

    if (
        sum_aga_basis == ZERO
        and oppsummering_dict.get("sumArbeidsgiveravgiftsgrunnlag") is not None
    ):
        sum_aga_basis = _dec(oppsummering_dict.get("sumArbeidsgiveravgiftsgrunnlag"))

    months = _parse_a07_months(mottatt)

    # Derive period bounds from fom/tomKalendermaaned, single kalendermaaned, or months[].
    year: int | None = None
    month_from: int | None = None
    month_to: int | None = None
    fom_ym = _parse_year_month(mottatt.get("fomKalendermaaned"))
    tom_ym = _parse_year_month(mottatt.get("tomKalendermaaned"))
    single_ym = _parse_year_month(mottatt.get("kalendermaaned"))
    if fom_ym is not None and tom_ym is not None and fom_ym[0] == tom_ym[0]:
        year = fom_ym[0]
        month_from = fom_ym[1]
        month_to = tom_ym[1]
    elif fom_ym is not None:
        year = fom_ym[0]
        month_from = fom_ym[1]
        month_to = tom_ym[1] if (tom_ym is not None and tom_ym[0] == fom_ym[0]) else fom_ym[1]
    elif single_ym is not None:
        year, month_from, month_to = single_ym[0], single_ym[1], single_ym[1]
    elif months:
        parsed_periods = [ym for m in months if (ym := _parse_year_month(m.period)) is not None]
        if parsed_periods:
            years = {y for y, _ in parsed_periods}
            if len(years) == 1:
                year = next(iter(years))
                month_from = min(mo for _, mo in parsed_periods)
                month_to = max(mo for _, mo in parsed_periods)

    # STRICTLY zero-PII: never store employee fnr, employee names, or orgnrs in safe_raw.
    safe_raw: dict[str, Any] = {
        "avstemmingsreferanse": reference,
        "avstemmingstidspunkt": str(mottatt.get("avstemmingstidspunkt") or "").strip() or None,
        "fom_kalendermaaned": str(mottatt.get("fomKalendermaaned") or "").strip() or None,
        "tom_kalendermaaned": str(mottatt.get("tomKalendermaaned") or "").strip() or None,
        "antall_inntektsmottakere": len(recipients),
        "maaneder": [
            {
                "periode": m.period,
                "sum_gross": f"{m.gross:.2f}",
                "sum_forskuddstrekk": f"{m.forskuddstrekk:.2f}",
                "sum_aga": f"{m.aga:.2f}",
                "sum_aga_basis": f"{m.aga_basis:.2f}",
            }
            for m in months
        ],
    }

    return A07DetailedReport(
        reference=reference,
        opplysningspliktig_orgnr=opplysningspliktig_orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        aga_zone=aga_zone,
        year=year,
        month_from=month_from,
        month_to=month_to,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_tax.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        recipients=recipients,
        months=tuple(months),
        safe_raw=safe_raw,
    )


_MAX_XML_DEPTH = 64


def _xml_element_to_data(element: ET.Element, *, _depth: int = 0) -> Any:
    if _depth > _MAX_XML_DEPTH:
        raise SkatteetatenAmeldingError("XML-strukturen i A07-filen er for dypt nøstet.")
    children = list(element)
    if not children:
        return (element.text or "").strip()

    result: dict[str, Any] = {}
    for child in children:
        tag = local_name(child.tag)
        value = _xml_element_to_data(child, _depth=_depth + 1)
        if tag in _XML_LIST_TAGS:
            existing = result.get(tag)
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[tag] = [value]
        elif tag in result:
            existing = result[tag]
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[tag] = [existing, value]
        else:
            result[tag] = value
    return result


def parse_a07_xml(raw_bytes: bytes, *, reference: str | None = None) -> A07DetailedReport:
    """Parse an Altinn/Skatteetaten A07 XML document using XXE-hardened Expat."""
    if not raw_bytes or not raw_bytes.strip():
        raise SkatteetatenAmeldingError("A07-filen er tom.")
    if len(raw_bytes) > MAX_A07_FILE_BYTES:
        raise SkatteetatenAmeldingError("A07-filen er for stor (maks 25 MB).")

    try:
        cleaned = raw_bytes
        if cleaned.startswith(b"\xef\xbb\xbf"):
            cleaned = cleaned[3:]
        if not cleaned.startswith((b"\xff\xfe", b"\xfe\xff")):
            cleaned = cleaned.lstrip(b" \t\r\n")
        root = parse_xml_bytes(cleaned)
    except DeclarationRefusedError as err:
        raise SkatteetatenAmeldingError(
            "XML-filen inneholder DTD eller eksterne entiteter som ikke er tillatt av "
            "sikkerhetsgrunner."
        ) from err
    except expat.ExpatError as err:
        raise SkatteetatenAmeldingError("Ugyldig XML-format i A07-filen.") from err

    root_tag = local_name(root.tag)
    parsed = _xml_element_to_data(root)
    if not isinstance(parsed, dict):
        raise SkatteetatenAmeldingError("Uventet XML-struktur i A07-filen.")

    body: dict[str, Any] = {"mottatt": parsed} if root_tag == "mottatt" else parsed
    return parse_a07_detailed_json(body, reference=reference)


def parse_a07_file(raw_bytes: bytes, *, reference: str | None = None) -> A07DetailedReport:
    """Auto-detect and parse an uploaded A07 file (JSON or XML, max 25 MB)."""
    if not raw_bytes or not raw_bytes.strip():
        raise SkatteetatenAmeldingError("A07-filen er tom.")
    if len(raw_bytes) > MAX_A07_FILE_BYTES:
        raise SkatteetatenAmeldingError("A07-filen er for stor (maks 25 MB).")

    trimmed = raw_bytes.lstrip(b"\xef\xbb\xbf").lstrip()
    if trimmed.startswith(b"{"):
        try:
            text = trimmed.decode("utf-8")
            body: Any = json.loads(text, parse_float=Decimal)
        except (UnicodeDecodeError, ValueError, RecursionError) as err:
            raise SkatteetatenAmeldingError("Ugyldig JSON-format i A07-filen.") from err
        if not isinstance(body, dict):
            raise SkatteetatenAmeldingError("A07 JSON-filen må inneholde et JSON-objekt.")
        return parse_a07_detailed_json(body, reference=reference)

    if trimmed.startswith(b"<"):
        return parse_a07_xml(trimmed, reference=reference)

    raise SkatteetatenAmeldingError(
        "Ukjent filformat. Last opp en a-melding eller A07-avstemmingsrapport i PDF-, JSON- "
        "eller XML-format fra Altinn."
    )
