"""Skattemelding and MVA validation/submission probes for :mod:`myntos.auth.digdir_check`.

Split out of :mod:`myntos.auth.digdir_check` so both modules stay concise and
below the file-size cap while preserving every CLI flag and test hook.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from myntos import __version__
from myntos.auth.idporten.client import GovernmentLogin
from myntos.core.config import Settings
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin, termin_for
from myntos.integrations.altinn.instances import AltinnInstanceError
from myntos.integrations.altinn.tokens import AltinnError, exchange_id_porten_token
from myntos.integrations.skatteetaten.client import SkatteetatenError
from myntos.integrations.skatteetaten.client import build_client as build_skattemelding_client
from myntos.integrations.skatteetaten.mva import MvaError
from myntos.integrations.skatteetaten.mva import build_client as build_mva_client
from myntos.skattemelding import envelope as skattemelding_envelope
from myntos.skattemelding import forhaandsfastsetting, xmlwriter
from myntos.skattemelding import schema as skattemelding_schema
from myntos.skattemelding import upersonlig as skattemelding_upersonlig
from myntos.skattemelding.errors import SkattemeldingError
from myntos.skattemelding.naeringsspesifikasjon import AccountFigures, Grunnlag
from myntos.skattemelding.naeringsspesifikasjon import build as build_naeringsspesifikasjon
from myntos.skattemelding.naeringsspesifikasjon import document as naeringsspesifikasjon_document


class _ReportLike(Protocol):
    def ok(self, step: str, detail: str = "") -> None: ...
    def fail(self, step: str, detail: str) -> None: ...
    def warn(self, step: str, detail: str) -> None: ...


def previous_termin(today: date) -> Termin:
    """The last two-month period that has ended by ``today``.

    Not the current one: a melding for a period still running is something no
    real company sends, and a validation that complains about the date would
    hide whatever it says about the lines.
    """
    current = termin_for(PeriodType.TO_MAANEDER, today)
    if current.index > 1:
        return Termin(PeriodType.TO_MAANEDER, current.year, current.index - 1)
    return Termin(PeriodType.TO_MAANEDER, current.year - 1, PeriodType.TO_MAANEDER.per_year)


# The books the --mva melding is built from: one sale at 25 % and one purchase
# with deductible input VAT, the two lines every ordinary melding has. Fixed
# rather than read from a database so the check needs no company set up first,
# and passed through the same aggregation as a real ledger's lines so the XML is
# what Myntos would send, not a hand-written imitation of it.
_SAMPLE_LINES = (
    melding_module.TaxedLine(
        code="3",
        rate=Decimal("0.25"),
        is_debit=False,
        base=Decimal("10000.00"),
        debit_tax=Decimal("0.00"),
        credit_tax=Decimal("2500.00"),
    ),
    melding_module.TaxedLine(
        code="1",
        rate=Decimal("0.25"),
        is_debit=True,
        base=Decimal("2000.00"),
        debit_tax=Decimal("500.00"),
        credit_tax=Decimal("0.00"),
    ),
)


def sample_melding(orgnr: str, today: date) -> melding_module.Melding:
    return melding_module.build(
        _SAMPLE_LINES,
        termin=previous_termin(today),
        category=Meldingskategori.ALMINNELIG,
        orgnr=orgnr,
    )


# The books the --skattemelding næringsspesifikasjon is built from: a small AS
# with a year of sales, purchases, wages, rent and interest, its tax at 22 %
# booked at the close, and the result disposed onto 2050. The balance holds
# exactly: the bank grew by the result before tax, the tax is still owed.
_SAMPLE_ACCOUNTS = (
    AccountFigures(
        "3000", "Salgsinntekt", "salgsinntekt", "3000", Decimal("0"), Decimal("-1200000")
    ),
    AccountFigures(
        "4300", "Innkjøp av varer", "varekostnad", "4005", Decimal("0"), Decimal("400000")
    ),
    AccountFigures("5000", "Lønn", "loennskostnad", "5000", Decimal("0"), Decimal("300000")),
    AccountFigures(
        "6300", "Leie lokale", "annenDriftskostnad", "6300", Decimal("0"), Decimal("120000")
    ),
    AccountFigures("8050", "Renteinntekt", "finansinntekt", "8050", Decimal("0"), Decimal("-2000")),
    AccountFigures("8150", "Rentekostnad", "finanskostnad", "8150", Decimal("0"), Decimal("1000")),
    AccountFigures(
        "8300", "Betalbar skatt", "skattekostnad", "8300", Decimal("0"), Decimal("83820")
    ),
    AccountFigures(
        "8960",
        "Overføringer annen egenkapital",
        "resultatDisponeringForSAF-T",
        "8800",
        Decimal("0"),
        Decimal("297180"),
    ),
    AccountFigures(
        "1920",
        "Bankinnskudd",
        "balanseverdiForOmloepsmiddel",
        "1920",
        Decimal("130000"),
        Decimal("511000"),
    ),
    AccountFigures(
        "2000", "Aksjekapital", "egenkapital", "2000", Decimal("-30000"), Decimal("-30000")
    ),
    AccountFigures(
        "2050", "Annen egenkapital", "egenkapital", "2050", Decimal("-100000"), Decimal("-397180")
    ),
    AccountFigures(
        "2500", "Betalbar skatt", "kortsiktigGjeld", "2500", Decimal("0"), Decimal("-83820")
    ),
)


def sample_grunnlag(year: int) -> Grunnlag:
    return Grunnlag(
        year=year,
        start=date(year, 1, 1),
        end=date(year, 12, 31),
        organisation_form="AS",
        year_closed=True,
        has_auditor=False,
        accounts=_SAMPLE_ACCOUNTS,
    )


async def check_skattemelding_validation(
    settings: Settings,
    report: _ReportLike,
    login: GovernmentLogin,
    orgnr: str,
    year: int,
    *,
    save_to: Path | None = None,
    submit: bool = False,
    last_day: date | None = None,
    payout: int | None = None,
    skattemelding_client_builder: Callable[[Settings], Any] = build_skattemelding_client,
    id_porten_exchanger: Callable[[str], Awaitable[Any]] = exchange_id_porten_token,
) -> None:
    """Fetch an AS's utkast, add a Myntos-built næringsspesifikasjon, and have it validated.

    Only reached after a TestID login, which refuses anything but a test
    issuer. A verdict of ``validertMedFeil`` is a warning, not a failure: the
    call worked, and what Skatteetaten finds is what is being asked for.

    With ``last_day``, the year is a wound-up company's last, as above.
    """
    client = skattemelding_client_builder(settings)
    final = last_day is not None
    if final:
        skd_host = (
            urlparse(settings.skatteetaten_idporten_api_base_url or "").hostname or ""
        ).lower()
        if not (skd_host == "sits.no" or skd_host.endswith(".sits.no")):
            report.fail("forhåndsfastsetting", "refused: not Skatteetaten's test environment")
            return
    try:
        if final:
            fetched = await forhaandsfastsetting.fetch_for_check(
                client,
                orgnr=orgnr,
                year=year,
                token=login.access_token,
                final=True,
                today=date.today(),
            )
        else:
            fetched = skattemelding_envelope.parse_fetch(
                await client.fetch(
                    inntektsaar=year,
                    identifier=orgnr,
                    variant="utkast",
                    id_porten_token=login.access_token,
                )
            )
        assessment = forhaandsfastsetting.resolve_format(fetched, final=final, year=year)
        early = assessment.early
        schema_year = assessment.schema_year
    except (SkatteetatenError, skattemelding_envelope.EnvelopeError, SkattemeldingError) as error:
        report.fail("skattemelding utkast", f"{error}\n{_reading(str(error), orgnr, year)}")
        return
    partsnummer = fetched.partsnummer
    if partsnummer is None:
        report.fail("skattemelding utkast", f"{fetched.type} {fetched.id} has no partsnummer")
        return
    report.ok(
        "skattemelding utkast",
        f"{fetched.type} {fetched.id}, partsnummer {partsnummer}"
        + (
            f", forhåndsfastsetting ({fetched.forhaandsfastsetting_format}, schema {schema_year})"
            if early
            else ""
        ),
    )

    grunnlag = replace(sample_grunnlag(year), schema_year=schema_year)
    if last_day is not None:
        grunnlag = replace(grunnlag, end=last_day, wound_up=True)
    nsp = build_naeringsspesifikasjon(grunnlag)
    nsp_xml = xmlwriter.write(
        skattemelding_schema.naeringsspesifikasjon(schema_year),
        naeringsspesifikasjon_document(nsp, partsreferanse=partsnummer),
    )
    completed, _ = skattemelding_upersonlig.complete(
        fetched,
        nsp,
        skattemelding_upersonlig.Answers(
            benefits_with_shareholders=False,
            wound_up=final,
            liquidation_payout=payout if early else None,
        ),
        schema_year=schema_year,
    )
    request = skattemelding_envelope.request_xml(
        year=year,
        melding=replace(fetched, content=completed),
        naeringsspesifikasjon=nsp_xml,
        innsendingstype=skattemelding_envelope.Innsendingstype.KOMPLETT,
        tin=orgnr,
        forhaandsfastsetting=early,
    )
    if save_to is not None:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / "naeringsspesifikasjon.xml").write_bytes(nsp_xml)
        (save_to / "skattemelding.xml").write_bytes(completed)
        (save_to / "skattemelding-request.xml").write_bytes(request)
    try:
        answer = await client.validate(
            inntektsaar=year, identifier=orgnr, payload=request, id_porten_token=login.access_token
        )
    except SkatteetatenError as error:
        report.fail("skattemelding validation", str(error))
        return
    if save_to is not None:
        (save_to / "skattemelding-validering.xml").write_bytes(answer.content)
        result = skattemelding_envelope.parse_validation(answer.content)
        for kind, content in result.documents.items():
            (save_to / f"{kind}.xml").write_bytes(content)
    else:
        result = skattemelding_envelope.parse_validation(answer.content)
    summary = (
        f"{orgnr} {year}: {result.result}"
        + (f" ({', '.join(result.reasons)})" if result.reasons else "")
        + f"\nMyntos: årsresultat {nsp.result}, skattemessig resultat {nsp.taxable_result}"
        + (
            f"\nSkatteetaten: beregnet skatt {result.computed_tax}"
            if result.computed_tax is not None
            else ""
        )
    )
    details = "".join(
        f"\n- {item.stage}/{item.type} {item.path or ''}: "
        f"sendt {item.received}, beregnet {item.computed}"
        for item in result.avvik
    ) + "".join(
        f"\n- veiledning [{item.strategy}] {item.type} {item.path or ''}: {item.text or ''}"
        for item in result.veiledninger
    )
    if result.accepted:
        report.ok("skattemelding validation", summary + details)
    else:
        report.warn("skattemelding validation", summary + details)
        return
    if submit:
        await submit_skattemelding(
            settings,
            report,
            login,
            orgnr,
            year,
            request,
            save_to,
            skattemelding_client_builder=skattemelding_client_builder,
            id_porten_exchanger=id_porten_exchanger,
        )


# How long --submit waits for Skatteetaten's answer after Altinn has taken the
# melding, and how often it looks. Skatteetaten's own notebook says only that
# the answer comes "litt" later.
_ANSWER_WAIT_SECONDS = 180
_ANSWER_POLL_SECONDS = 15


async def submit_skattemelding(
    settings: Settings,
    report: _ReportLike,
    login: GovernmentLogin,
    orgnr: str,
    year: int,
    request: bytes,
    save_to: Path | None,
    *,
    skattemelding_client_builder: Callable[[Settings], Any] = build_skattemelding_client,
    id_porten_exchanger: Callable[[str], Awaitable[Any]] = exchange_id_porten_token,
) -> None:
    """File a validated envelope in TT02, as the send route does, and wait for the answer.

    Refuses anything but TT02's Altinn app: the TestID login already keeps this
    to test, and a filing is the one thing this module must never do anywhere
    else, so it is checked twice.
    """
    app_url = settings.altinn_skattemelding_app_url or ""
    app_host = (urlparse(app_url).hostname or "").lower()
    if not app_host.endswith(".tt02.altinn.no"):
        report.fail("skattemelding submission", f"refused: {app_url!r} is not TT02's Altinn app")
        return
    client = skattemelding_client_builder(settings)
    try:
        altinn_token = (await id_porten_exchanger(login.access_token)).value
        instance = await client.create_instance(
            altinn_token=altinn_token, inntektsaar=year, organisation_number=orgnr
        )
        await client.upload_envelope(instance.ref, altinn_token=altinn_token, envelope=request)
        await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except (AltinnError, AltinnInstanceError) as error:
        report.fail("skattemelding submission", str(error))
        return
    report.ok("skattemelding submission", f"instance {instance.ref.path} submitted")

    waited = 0
    while True:
        try:
            answer = await client.feedback(instance.ref, altinn_token=altinn_token)
        except AltinnInstanceError as error:
            report.warn("skattemelding answer", str(error))
            return
        if answer.content is not None or waited >= _ANSWER_WAIT_SECONDS:
            break
        await asyncio.sleep(_ANSWER_POLL_SECONDS)
        waited += _ANSWER_POLL_SECONDS
    label, text = answer.outcome
    if answer.content is None:
        report.warn(
            "skattemelding answer",
            f"none after {waited} s (task {answer.instance.current_task}); "
            f"read it later from instance {instance.ref.path}",
        )
        return
    if save_to is not None:
        (save_to / "skattemelding-tilbakemelding.xml").write_bytes(answer.content)
    report.ok(
        "skattemelding answer",
        f"{label or 'no status label'}: {text or ''} ({len(answer.content)} bytes)",
    )


async def check_mva_validation(
    settings: Settings,
    report: _ReportLike,
    login: GovernmentLogin,
    orgnr: str,
    *,
    save_to: Path | None = None,
    today: date | None = None,
    mva_client_builder: Callable[[Settings], Any] = build_mva_client,
) -> None:
    """Send a Myntos-built MVA-melding to Skatteetaten's validation endpoint."""
    melding = sample_melding(orgnr, today or date.today())
    xml = melding_module.melding_xml(
        melding,
        reference=f"digdir-check-{uuid.uuid4()}",
        system_version=__version__,
    )
    if save_to is not None:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / "mva-melding.xml").write_bytes(xml)

    try:
        answer = await mva_client_builder(settings).validate(
            xml, id_porten_token=login.access_token
        )
    except MvaError as error:
        report.fail(
            "mva validation",
            f"{error}\n"
            f"host: {settings.skatteetaten_mva_api_base_url}\n"
            "a 403 is the scope: skatteetaten:mvameldingvalidering must be on\n"
            "  the ID-porten client and in IDPORTEN_SCOPES. A reset connection is\n"
            "  the host - the documented sbstest host did that on 2026-10-06",
        )
        return
    if save_to is not None:
        (save_to / "valideringsresultat.xml").write_bytes(answer.content)

    result = melding_module.parse_validation(answer.content)
    summary = (
        f"{melding.termin.label} for {orgnr}, "
        f"fastsatt {melding_module.format_amount(melding.fastsatt_merverdiavgift)}\n"
        f"verdict: {result.status}"
    )
    findings = "".join(
        f"\n- [{avvik.alvorlighet or '?'}] {avvik.kode or ''} {avvik.sti}: {avvik.melding}"
        + (f" ({avvik.detaljer})" if avvik.detaljer else "")
        for avvik in result.avvik
    )
    if result.blocks_submission:
        report.warn("mva validation", summary + findings)
        return
    report.ok("mva validation", summary + findings)


# A 5xx carries no meaning about the request, so it is matched before the
# table below rather than being given a phrase of its own.
_SERVER_ERROR = re.compile(r"failed \(5\d\d\)")

# What Skatteetaten's own words mean, for the three answers seen so far. Worth
# translating because two of them are 403s that say nothing about
# authorization: the auth chain can be entirely correct and still land here.
_MEANINGS = (
    (
        "SME-EKSTERN-005",
        "there is no logged-in person whose Altinn rights Skatteetaten could\n"
        "  check: a Maskinporten token without a systembruker for this taxpayer.\n"
        "  Read it with an ID-porten login, or set up the systembruker",
    ),
    (
        "ikke tilgjengelig",
        "authorized, and refused on data grounds: no melding this API will serve.\n"
        "  Expected for a person's own melding - none of our synthetic people\n"
        "  have had one served, for any year. The org path works: pass --org\n"
        "  with a company this person holds Altinn rights for",
    ),
    (
        "Skatteplikt ikke registrert",
        "authorized, and this identifier is not a taxpayer for that year. An ENK\n"
        "  files on its innehaver's fodselsnummer, not on the orgnr",
    ),
)


def _reading(error: str, pid: str, year: int) -> str:
    """A line saying what Skatteetaten's answer actually means."""
    if _SERVER_ERROR.search(error):
        return (
            "Skatteetaten's own fault, not the setup: a 5xx means the test API\n"
            "  is degraded. Seen as both 504s and HTML error pages from the\n"
            "  gateway. Wait and run this again before changing anything"
        )
    for phrase, meaning in _MEANINGS:
        if phrase in error:
            return meaning
    return (
        f"if this is 'not found', check that {pid} has a melding for {year} -\n"
        "  test_data/README.md lists which years ours have"
    )
