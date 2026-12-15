"""The melding a check starts from, prepared first for a wound-up company's last year.

In an ordinary year Skatteetaten serves the company's skattemelding from the
spring after, and the check fetches it. A company wound up during the year
files that year early, as a forhåndsfastsetting (skatteforvaltningsloven
§ 8-2), when Skatteetaten has no melding for it yet: ``GET`` answers 403
«Skatteplikt ikke registrert», or serves an ordinary one without the marker,
until it is asked to prepare one (``klargjoerforhaandsfastsetting``), and then
serves it a little later, marked with the format to file in. Proven in TT02
on 2026-10-22; docs/integrations/skatteetaten.md has what was seen.

Here, not in the route, so that the route and the TT02 diagnostic
(:mod:`myntos.auth.digdir_check`) run the same steps. No database: the caller
says whether the year is the company's last (``final``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date

from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import codes, envelope, schema
from myntos.skattemelding.errors import (
    SkattemeldingNotAvailableError,
    SkattemeldingYearNotSupportedError,
)

logger = logging.getLogger(__name__)

# How long a check waits for the melding Skatteetaten prepares: about 20
# seconds in TT02, and Skatteetaten's own notebook only says "litt". Past this
# the person is asked to press again, rather than the request held open.
WAITS: tuple[float, ...] = (5.0, 5.0, 5.0, 5.0, 5.0, 5.0)

# No melding for the taxpayer (yet): what a fetch answers before preparing.
_NOT_THERE = (403, 404)

# Skatteetaten's refusals of ``klargjoerforhaandsfastsetting``, in the person's
# terms (docs/api-v2, "Klargjør part for forhåndsfastsetting").
_REFUSALS = {
    "PART_HAR_UGYLDIG_STATUS_I_ER": (
        "Skatteetaten tar bare imot forhåndsfastsetting for et selskap Enhetsregisteret har "
        "registrert som oppløst, slettet, konkurs eller under tvangsoppløsning. Meld "
        "oppløsningen til Brønnøysundregistrene først, og kontroller igjen når den er registrert."
    ),
    "FORHAANDSFASTSETTING_ER_IKKE_STOETTET_FOR_INNTEKTSAAR": (
        "Skatteetaten tar ikke imot forhåndsfastsetting for {year}."
    ),
    "PART_TYPE_ER_IKKE_STOETTET": (
        "Skatteetaten tar bare imot forhåndsfastsetting for selskaper, ikke for personer."
    ),
}


async def _fetch(
    client: skattemelding_integration.SkattemeldingClient,
    orgnr: str,
    year: int,
    token: str | None,
    *,
    systemuser_org: str | None = None,
    external_ref: str | None = None,
) -> envelope.FetchedMelding | None:
    """Gjeldende, or None when Skatteetaten has none for the taxpayer and year."""
    try:
        if systemuser_org is not None:
            raw = await client.fetch(
                inntektsaar=year,
                identifier=orgnr,
                id_porten_token=token,
                systemuser_org=systemuser_org,
                external_ref=external_ref,
            )
        else:
            raw = await client.fetch(
                inntektsaar=year,
                identifier=orgnr,
                id_porten_token=token,
            )
        return envelope.parse_fetch(raw)
    except skattemelding_integration.SkatteetatenError as error:
        if error.status_code in _NOT_THERE:
            return None
        raise


async def fetch_for_check(
    client: skattemelding_integration.SkattemeldingClient,
    *,
    orgnr: str,
    year: int,
    token: str | None,
    final: bool,
    today: date,
    systemuser_org: str | None = None,
    external_ref: str | None = None,
) -> envelope.FetchedMelding:
    """The melding to complete and check: gjeldende, prepared first when it has to be.

    Asked to prepare only when needed: the fetch first, so a melding already
    prepared or filed is used as it is. For an ordinary year a missing melding
    is Skatteetaten's error as before (it raises). For the last year it is
    prepared while the calendar year runs; once the year is over, the ordinary
    melding is the one to file and is used as it comes.
    """
    if not final:
        if systemuser_org is not None:
            raw = await client.fetch(
                inntektsaar=year,
                identifier=orgnr,
                id_porten_token=token,
                systemuser_org=systemuser_org,
                external_ref=external_ref,
            )
        else:
            raw = await client.fetch(
                inntektsaar=year,
                identifier=orgnr,
                id_porten_token=token,
            )
        return envelope.parse_fetch(raw)
    fetched = await _fetch(
        client,
        orgnr,
        year,
        token,
        systemuser_org=systemuser_org,
        external_ref=external_ref,
    )
    if fetched is not None and (
        fetched.forhaandsfastsetting_format is not None or today > date(year, 12, 31)
    ):
        return fetched

    if systemuser_org is not None:
        answer = await client.prepare_forhaandsfastsetting(
            inntektsaar=year,
            identifier=orgnr,
            id_porten_token=token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
    else:
        answer = await client.prepare_forhaandsfastsetting(
            inntektsaar=year,
            identifier=orgnr,
            id_porten_token=token,
        )
    if answer not in (skattemelding_integration.PREPARED, "PART_HAR_GJELDENDE"):
        message = _REFUSALS.get(answer)
        if message is None:
            logger.error(
                "Skatteetaten refused forhåndsfastsetting with unknown code %s for year %s",
                answer,
                year,
            )
        elif answer == "PART_TYPE_ER_IKKE_STOETTET":
            logger.error(
                "Skatteetaten refused forhåndsfastsetting with part type error (%s) for year %s",
                answer,
                year,
            )
        elif answer == "FORHAANDSFASTSETTING_ER_IKKE_STOETTET_FOR_INNTEKTSAAR" and today <= date(
            year, 12, 31
        ):
            logger.error(
                "Skatteetaten refused forhåndsfastsetting for active year %s (%s)",
                year,
                answer,
            )
        else:
            logger.warning(
                "Skatteetaten refused forhåndsfastsetting with code %s for year %s",
                answer,
                year,
            )
        raise SkattemeldingNotAvailableError(
            message.format(year=year)
            if message is not None
            else f"Skatteetaten kunne ikke gjøre klar skattemeldingen for {year} ({answer}). "
            "Prøv igjen senere."
        )
    for wait in WAITS:
        await asyncio.sleep(wait)
        fetched = await _fetch(
            client,
            orgnr,
            year,
            token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
        if fetched is None:
            continue
        # After PART_HAR_GJELDENDE there is nothing to wait for: what is there
        # is what Skatteetaten holds.
        if (
            fetched.forhaandsfastsetting_format is not None
            or answer != skattemelding_integration.PREPARED
        ):
            return fetched
    if answer == "PART_HAR_GJELDENDE":
        logger.error(
            "Skatteetaten reported PART_HAR_GJELDENDE for year %s but melding remained "
            "unavailable after %d polls",
            year,
            len(WAITS),
        )
    else:
        logger.warning(
            "Skatteetaten forhåndsfastsetting melding not ready after %d polls for year %s",
            len(WAITS),
            year,
        )
    raise SkattemeldingNotAvailableError(
        f"Skatteetaten gjør klar skattemeldingen for {year} som forhåndsfastsetting. Det tar "
        "gjerne et minutt; trykk «Kontroller hos Skatteetaten» igjen om litt."
    )


@dataclass(frozen=True)
class AssessmentFormat:
    """Whether a fetched melding is a forhåndsfastsetting, and which schema year it uses."""

    early: bool
    #: The income year whose XSDs and code lists Skatteetaten expects: ``year``
    #: for ordinary returns and ``aaretsSkattemelding``, ``year - 1`` for
    #: ``fjoraaretsSkattemelding``.
    schema_year: int
    #: Raw ``forhaandsfastsettingsformattype`` when ``early`` is True, else None.
    format_type: str | None = None


def _has_upersonlig_schema(schema_year: int) -> bool:
    return (
        schema_year in schema.NAERINGSSPESIFIKASJON
        and schema_year in schema.SKATTEMELDING_UPERSONLIG
        and schema_year in codes.YEARS
    )


def resolve_format(fetched: envelope.FetchedMelding, *, final: bool, year: int) -> AssessmentFormat:
    """Determine whether ``fetched`` is a forhåndsfastsetting and which schema year it needs.

    In Skatteetaten production, dissolved companies filing during calendar year N
    receive ``forhaandsfastsettingsformattype = fjoraaretsSkattemelding`` until
    year N's ordinary model opens early in year N+1. That return carries
    ``<inntektsaar>N</inntektsaar>`` while using year N-1's XSDs and code lists,
    with ``<navneromVedForhaandsfastsetting>`` on each request envelope document.

    Refusals caused by a missing Myntos schema or an unknown Skatteetaten format
    are logged at ERROR so they land on ``/drift/`` and notify the operator
    without customer data (docs/operator.md).
    """
    found = fetched.forhaandsfastsetting_format
    if found is None:
        if not _has_upersonlig_schema(year):
            logger.error(
                "Skatteetaten served ordinary skattemelding for unsupported schema year %s",
                year,
            )
            raise SkattemeldingYearNotSupportedError(
                f"Myntos har ikke Skatteetatens skjema for skattemeldingen for {year} ennå. "
                "Lever skattemeldingen gjennom et annet regnskaps- eller årsoppgjørsprogram, "
                "eller kontakt Skatteetaten om utsatt frist."
            )
        return AssessmentFormat(early=False, schema_year=year, format_type=None)
    if not final:
        logger.warning(
            "Skatteetaten served forhåndsfastsetting melding (%s) for year %s while books are not "
            "wound up",
            found,
            year,
        )
        raise SkattemeldingNotAvailableError(
            f"Skatteetaten har gjort klar skattemeldingen for {year} som forhåndsfastsetting, "
            "for et selskap som er oppløst, men regnskapet i Myntos løper til 31. desember. "
            "Avslutt regnskapet ved oppløsningen under Årsavslutning, og kontroller igjen."
        )
    if found == envelope.THIS_YEARS_FORMAT:
        schema_year = year
        if not _has_upersonlig_schema(schema_year):
            logger.error(
                "Skatteetaten requested forhåndsfastsetting format %s requiring unsupported "
                "schema year %s for income year %s",
                found,
                schema_year,
                year,
            )
            raise SkattemeldingYearNotSupportedError(
                f"Skatteetaten ber om forhåndsfastsetting for {year} i årets skjema "
                f"({schema_year}), men Myntos har ikke Skatteetatens skjema for {schema_year} "
                "ennå. Lever skattemeldingen gjennom et annet regnskaps- eller "
                "årsoppgjørsprogram, eller kontakt Skatteetaten om utsatt frist."
            )
        return AssessmentFormat(early=True, schema_year=schema_year, format_type=found)
    if found == envelope.LAST_YEARS_FORMAT:
        schema_year = year - 1
        if not _has_upersonlig_schema(schema_year):
            logger.error(
                "Skatteetaten requested forhåndsfastsetting format %s requiring unsupported "
                "schema year %s for income year %s",
                found,
                schema_year,
                year,
            )
            raise SkattemeldingYearNotSupportedError(
                f"Skatteetaten ber om forhåndsfastsetting for {year} i fjorårets skjema "
                f"({schema_year}), men Myntos har ikke Skatteetatens skjema for {schema_year}. "
                "Lever skattemeldingen gjennom et annet regnskaps- eller årsoppgjørsprogram, "
                "eller kontakt Skatteetaten om utsatt frist."
            )
        return AssessmentFormat(early=True, schema_year=schema_year, format_type=found)
    logger.error(
        "Skatteetaten served forhåndsfastsetting in unknown format %s for year %s",
        found,
        year,
    )
    raise SkattemeldingYearNotSupportedError(
        f"Skatteetaten ber om forhåndsfastsetting for {year} i et ukjent format ({found}) som "
        "Myntos ikke støtter. Lever skattemeldingen gjennom et annet regnskaps- eller "
        "årsoppgjørsprogram, eller kontakt Skatteetaten om utsatt frist."
    )


def is_early(fetched: envelope.FetchedMelding, *, final: bool, year: int) -> bool:
    """Whether the melding is a forhåndsfastsetting, refused where Myntos cannot file it so."""
    return resolve_format(fetched, final=final, year=year).early
