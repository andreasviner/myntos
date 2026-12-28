"""Check the Digdir setup, one step at a time, and say which step broke.

    uv run python -m myntos.auth.digdir_check

Every failure in this chain arrives as a status code with no explanation.
Maskinporten answers `invalid_client` whether the client id is wrong, the key was
never registered, or the `kid` does not match. Altinn answers 401 both for a
token it will not accept and for a token that was never exchanged. Skatteetaten
answers 403 for a scope that exists but has not been granted to your
organization. None of those tell you which of the possibilities you are looking
at, and all of them are configuration.

So this walks the chain in dependency order and stops at the first failure,
reporting what was actually attempted and what would fix it:

1. configuration present
2. the Maskinporten key loads, and its `kid` is the one that will be sent
3. Maskinporten's discovery document is reachable
4. Maskinporten issues a token for the Altinn instance scopes
5. Altinn exchanges that token
6. Skatteetaten's skattemelding scope (optional: fails until granted, and a
   failure here is information rather than a broken setup)
7. the ID-porten key loads
8. ID-porten accepts the client id and redirect URI when a login is started

Step 8 is as far as this goes without test data. Given one, it goes further::

    uv run python -m myntos.auth.digdir_check --person <synthetic fnr>

which logs in as that synthetic person through TestID, exchanges the token for
an Altinn one, lists the companies they may report for, and reads their
skattemelding: the steps a machine token cannot do, and the only way the
ID-porten `kid` is ever exercised. The person
must be synthetic (Tenor, +80 on the month digits) and have tax data for the
income year; `test_data/README.md` records which of ours do.

With ``--mva <orgnr>`` as well, the same login is used to send an MVA-melding
for that company to Skatteetaten's *validation* endpoint::

    uv run python -m myntos.auth.digdir_check --person <fnr> --mva <orgnr>

The melding is built by the code that builds a real one (``domain.mva.melding``)
from a fixed, small set of lines, so what Skatteetaten finds wrong with it is
what it would find wrong with a company's. Validation files nothing: it is the
step before an Altinn instance exists, and this check stops there. It never
creates an instance and never calls ``process/next``, in test as in anything
else. ``--save <dir>`` keeps the melding and the answer.

With ``--skattemelding <orgnr>`` the login validates a skattemelding with a
næringsspesifikasjon for that aksjeselskap instead::

    uv run python -m myntos.auth.digdir_check --person <fnr> --skattemelding <orgnr> --year 2025

It fetches the company's utkast for the year, builds a næringsspesifikasjon
with the code that builds a real one (``myntos.skattemelding``) from a fixed,
small set of synthetic books, puts both in the envelope and sends it to
``/valider``. Skatteetaten says it keeps nothing a validation is sent, and this
goes no further: no Altinn instance, no ``process/next``. ``--save <dir>``
keeps the envelope, the næringsspesifikasjon and the answer.

**The one exception is ``--submit``**, which, after a validation Skatteetaten
accepted, files that envelope through the Altinn app the way
``api.v1.skattemelding`` does (instance, upload, both ``process/next``) and
waits a while for Skatteetaten's answer. It exists to prove the last step of
the chain once, in TT02, with a synthetic company, because a submission is a
filing even there and no stub can say what Skatteetaten does with one. It
refuses unless the Altinn app is TT02's, on top of the TestID login the person
chain already requires (``--year`` as above)::

    uv run python -m myntos.auth.digdir_check --person <fnr> --skattemelding <orgnr> --submit

With ``--opplost <last day>`` the skattemelding is a wound-up company's last
year, filed early as a forhåndsfastsetting: Skatteetaten is asked to prepare
the melding when it has none (``klargjoerforhaandsfastsetting``, which in TT02
works for any synthetic company, because the check that it is dissolved is
switched off there), the books end on that day, and
``--likvidasjonsvederlag <kroner>`` is the payout stated. The same code the
check route runs (``myntos.skattemelding.forhaandsfastsetting``)::

    uv run python -m myntos.auth.digdir_check --person <fnr> --skattemelding <orgnr> \
        --year 2026 --opplost 2026-07-21 --likvidasjonsvederlag 5854

Preparing a melding changes Skatteetaten's state for the synthetic company in
TT02, as filing does; it is refused anywhere else.

It is a diagnostic, not a test: it talks to the real services with the real
credentials, and requesting a token is free and leaves no trace worth worrying
about. Without ``--submit`` nothing is submitted or created anywhere, and
nothing is written except where ``--save`` says; every call is a read, or a
validation, which files nothing. Tokens are never printed; a token's presence
is reported, never its value.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from myntos.auth._digdir_check_filings import (
    _reading as _reading,
)
from myntos.auth._digdir_check_filings import (
    check_mva_validation,
    check_skattemelding_validation,
)
from myntos.auth._digdir_check_filings import (
    previous_termin as previous_termin,
)
from myntos.auth._digdir_check_filings import (
    sample_grunnlag as sample_grunnlag,
)
from myntos.auth._digdir_check_filings import (
    sample_melding as sample_melding,
)
from myntos.auth.idporten.client import (
    GovernmentLogin,
    IdPortenError,
    build_client,
    new_pkce_pair,
)
from myntos.auth.idporten.client import is_configured as idporten_is_configured
from myntos.auth.idporten.testid import headless_login
from myntos.auth.maskinporten.client import (
    JwtGrantTokenProvider,
    MaskinportenError,
    build_token_provider,
)
from myntos.auth.signing_keys import SigningKeyError, load_signing_key
from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn.authorized_parties import fetch_authorized_parties, flatten
from myntos.integrations.altinn.tokens import (
    INSTANCE_SCOPES,
    AltinnError,
    exchange_id_porten_token,
    exchange_token,
)
from myntos.integrations.skatteetaten.client import SCOPE as SKATTEMELDING_SCOPE
from myntos.integrations.skatteetaten.client import SkatteetatenError
from myntos.integrations.skatteetaten.client import build_client as build_skattemelding_client
from myntos.integrations.skatteetaten.mva import build_client as build_mva_client

_OK = "  ok  "
_FAIL = " fail "
_SKIP = " skip "
_WARN = " warn "

# The income year --person reads unless told otherwise. Which years exist differs
# per test person and per entity (test_data/README.md lists ours), and asking for
# a year a taxpayer has no melding for returns nothing - which reads like a
# broken integration and is a calendar. Hence an argument, with the year most of
# our synthetic people actually have as the default.
_DEFAULT_INCOME_YEAR = 2024


@dataclass
class Report:
    """What happened, accumulated so the summary can be written at the end."""

    failed = False
    warned = False

    def ok(self, step: str, detail: str = "") -> None:
        self._line(_OK, step, detail)

    def fail(self, step: str, detail: str) -> None:
        self.failed = True
        self._line(_FAIL, step, detail)

    def skip(self, step: str, detail: str) -> None:
        self._line(_SKIP, step, detail)

    def warn(self, step: str, detail: str) -> None:
        self.warned = True
        self._line(_WARN, step, detail)

    @staticmethod
    def _line(status: str, step: str, detail: str) -> None:
        print(f"[{status}] {step}")
        if detail:
            for line in detail.splitlines():
                print(f"         {line}")


def _check_configuration(settings: Settings, report: Report) -> bool:
    """Is there enough configuration to attempt anything at all?"""
    missing = []
    if not (settings.maskinporten_client_id or "").strip():
        missing.append("MASKINPORTEN_CLIENT_ID (Detaljer tab of the client)")
    if settings.maskinporten_key_file is None:
        missing.append("MASKINPORTEN_JWK_PATH (path to the private key)")
    if missing:
        report.fail("configuration", "not set:\n" + "\n".join(f"- {name}" for name in missing))
        return False
    report.ok("configuration", f"client {settings.maskinporten_client_id}")
    return True


def _check_key(settings: Settings, report: Report) -> bool:
    """Does the key load, and which `kid` will the grant actually send?"""
    path = settings.maskinporten_key_file
    if path is None:
        # Unreachable: _check_configuration returns False first. Handled rather
        # than asserted so a reordering of the steps degrades into a message.
        report.fail("client key", "MASKINPORTEN_JWK_PATH is not set")
        return False
    try:
        key = load_signing_key(path, kid=settings.maskinporten_kid)
    except SigningKeyError as error:
        report.fail("client key", str(error))
        return False
    report.ok(
        "client key",
        f"{path.name}, {key.key.key_size}-bit\n"
        f"kid sent in the JWT header: {key.kid}\n"
        "this must be the kid the key is registered under in Samarbeidsportalen",
    )
    return True


async def _check_maskinporten(settings: Settings, report: Report) -> str | None:
    """Discovery, then a real token for the Altinn instance scopes."""
    try:
        provider = build_token_provider(settings)
    except MaskinportenError as error:
        report.fail("maskinporten client", str(error))
        return None
    if not isinstance(provider, JwtGrantTokenProvider):
        report.fail("maskinporten client", "no real token provider was built")
        return None

    try:
        token = await provider.get_access_token(INSTANCE_SCOPES)
    except MaskinportenError as error:
        report.fail(
            "maskinporten token",
            f"{error}\n"
            "invalid_client: the client id, or the kid above, is not what the\n"
            "  portal has - check the Detaljer and Nokler tabs\n"
            "invalid_grant: a clock problem, or aud is not the issuer exactly\n"
            "invalid_scope: a requested scope is not granted to this client",
        )
        return None
    report.ok("maskinporten token", f"issued for {' '.join(INSTANCE_SCOPES)}")
    return token


async def _check_altinn(token: str, settings: Settings, report: Report) -> None:
    """The exchange every Altinn 3 app call depends on."""
    try:
        exchanged = await exchange_token(token, plane="maskinporten")
    except AltinnError as error:
        report.fail(
            "altinn exchange",
            f"{error}\n"
            f"platform: {settings.altinn_platform_base_url}\n"
            "a 401 here usually means the Maskinporten token lacks the\n"
            "  altinn:instances scopes, or the platform URL is the wrong environment",
        )
        return
    report.ok(
        "altinn exchange",
        f"altinn token valid until {exchanged.usable_until:%H:%M:%S} UTC",
    )


async def _check_skattemelding_scope(settings: Settings, report: Report) -> None:
    """Optional: whether Skatteetaten has granted the skattemelding scope yet.

    Not part of a working setup. The scope can sit on the client marked "Tilgang
    mangler" for weeks while the ekstern-Jira application is processed, in test
    as well as production, so a refusal here is a status report and not a fault.
    """
    if SKATTEMELDING_SCOPE not in settings.maskinporten_scopes.split():
        report.skip(
            "skattemelding scope",
            f"{SKATTEMELDING_SCOPE} is not in MASKINPORTEN_SCOPES\n"
            "add it once Skatteetaten grants access; requesting an ungranted\n"
            "  scope fails the whole token request, so leaving it out is correct",
        )
        return
    try:
        provider = build_token_provider(settings)
        await provider.get_access_token((SKATTEMELDING_SCOPE,))
    except MaskinportenError as error:
        report.warn(
            "skattemelding scope",
            f"not usable yet: {error}\n"
            "expected until Skatteetaten grants the scope to your organization",
        )
        return
    report.ok("skattemelding scope", "granted and usable")


async def _check_idporten(settings: Settings, report: Report) -> None:
    """ID-porten cannot be checked without a person, so only report readiness.

    A login needs a browser and a Tenor test user at the other end, which is not
    something a command can stand in for. What can be checked is whether the
    configuration would let one start.
    """
    if not idporten_is_configured(settings):
        report.skip(
            "id-porten",
            "not fully configured. A submission needs it; a read does not.\n"
            "needs IDPORTEN_CLIENT_ID, IDPORTEN_REDIRECT_URI, and either\n"
            "  IDPORTEN_JWK_PATH (+ IDPORTEN_KID) or IDPORTEN_CLIENT_SECRET",
        )
        return
    path = settings.idporten_key_file
    if path is not None:
        try:
            key = load_signing_key(path, kid=settings.idporten_kid)
        except SigningKeyError as error:
            report.fail("id-porten", str(error))
            return
        report.ok("id-porten key", f"{path.name}\nkid: {key.kid}")
    else:
        report.ok("id-porten key", "authenticating with a client secret")
    await _check_idporten_authorization(settings, report)


async def _check_idporten_authorization(settings: Settings, report: Report) -> None:
    """Ask ID-porten whether it recognises the client and the redirect URI.

    A login cannot be automated: it wants a browser and a Tenor test user at the
    other end. But the *start* of one can be: the authorization endpoint has to
    decide whether this ``client_id`` exists and whether the ``redirect_uri``
    matches what was registered, and it decides that before any person is
    involved.

    The distinction in the answer is the useful part, and it comes from OAuth's
    own rules. An unknown client or an unregistered redirect URI cannot be
    reported *to* that URI (the server has no reason to trust it), so ID-porten
    answers with an error of its own. Anything else (a bad scope, say) is
    reported by redirecting to the URI with ``error=`` on it. So a redirect back
    to our own URI proves the client and the URI are both right, and an error
    page proves one of them is not.

    The ``kid`` is not exercised here: it is only checked when a code is
    exchanged for a token, which needs a real login.
    """
    try:
        client = build_client(settings)
    except IdPortenError as error:
        report.fail("id-porten authorization", str(error))
        return

    pkce = new_pkce_pair()
    try:
        url = await client.authorization_url(
            state="digdir-check", nonce="digdir-check", code_challenge=pkce.challenge
        )
    except IdPortenError as error:
        report.fail("id-porten authorization", str(error))
        return

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10.0), trust_env=False, follow_redirects=False
    ) as http:
        try:
            # Not followed: the answer we want is this one response, and following
            # it would start walking through a login UI.
            response = await http.get(url, follow_redirects=False)
        except httpx.HTTPError as error:
            report.warn("id-porten authorization", f"could not reach ID-porten: {error}")
            return

    location = response.headers.get("location", "")
    redirect_uri = client.redirect_uri
    if location.startswith(redirect_uri):
        # Reached our own URI, so both it and the client id are registered. An
        # error carried on it is about the request's contents - the scopes.
        if "error=" in location:
            report.warn(
                "id-porten authorization",
                "the client and redirect URI are registered, but the request was\n"
                f"  refused: {location.split('?', 1)[-1][:160]}\n"
                "a scope in IDPORTEN_SCOPES is probably not granted yet",
            )
            return
        report.ok("id-porten authorization", "client and redirect URI accepted")
        return

    if response.status_code in {httpx.codes.FOUND, httpx.codes.SEE_OTHER, httpx.codes.OK}:
        report.ok(
            "id-porten authorization",
            "client and redirect URI accepted (ID-porten offered a login)",
        )
        return

    report.fail(
        "id-porten authorization",
        f"ID-porten refused to start the login ({response.status_code})\n"
        f"client_id: {settings.idporten_client_id}\n"
        f"redirect_uri: {redirect_uri}\n"
        "one of those two is not what the portal has - the redirect URI must\n"
        "  match byte for byte, and ID-porten wants the loopback literal\n"
        "  127.0.0.1 rather than the name localhost\n"
        f"{response.text[:200]}",
    )


async def _check_person_chain(
    settings: Settings,
    report: Report,
    pid: str,
    year: int,
    org: str | None = None,
    mva_org: str | None = None,
    save_to: Path | None = None,
    skattemelding_org: str | None = None,
    submit: bool = False,
    last_day: date | None = None,
    payout: int | None = None,
) -> None:
    """The person-present half, end to end, for one synthetic test person.

    Only reachable with ``--person``, and only in the test environment: it logs
    in as a synthetic person through TestID, exchanges that for an Altinn token,
    and reads their skattemelding. Those three steps are the ones a machine token
    cannot do, and until they run once nothing has proven that the ID-porten
    ``kid`` matches, that Altinn will accept a person's token, or that
    Skatteetaten will answer for a taxpayer.
    """
    try:
        client = build_client(settings)
        login = await headless_login(client, pid=pid, acr=settings.idporten_acr_values)
    except IdPortenError as error:
        report.fail("testid login", str(error))
        return
    report.ok("testid login", f"pid={login.pid} acr={login.acr}")

    try:
        altinn = await exchange_id_porten_token(login.access_token)
    except AltinnError as error:
        report.fail(
            "altinn exchange (person)",
            f"{error}\n"
            "the scope is the cause, not the person: the ID-porten client needs\n"
            "  at least one altinn:* scope registered on it in Samarbeidsportalen\n"
            "  and requested in IDPORTEN_SCOPES, or its token has no audience\n"
            "  Altinn recognises. authorizedparties alone is enough - production\n"
            "  runs on exactly that. A browser session at tt02.altinn.no is not a\n"
            "  prerequisite - that was tried and changed nothing",
        )
        # Deliberately not a return. Only the Altinn *submission* path needs this
        # token; Skatteetaten's REST API takes the ID-porten token directly, so
        # the fetch below is worth attempting either way - and it is the step
        # that answers whether this person may represent the taxpayer at all.
    else:
        report.ok("altinn exchange (person)", f"usable until {altinn.usable_until:%H:%M:%S} UTC")
        await _check_authorized_parties(altinn.value, report)

    await _check_fetch(settings, report, login, pid, year, label="skattemelding fetch")
    if org is not None:
        await _check_fetch(settings, report, login, org, year, label="skattemelding fetch (org)")
    if mva_org is not None:
        await _check_mva_validation(settings, report, login, mva_org, save_to=save_to)
    if skattemelding_org is not None:
        await _check_skattemelding_validation(
            settings,
            report,
            login,
            skattemelding_org,
            year,
            save_to=save_to,
            submit=submit,
            last_day=last_day,
            payout=payout,
        )


async def _check_authorized_parties(altinn_token: str, report: Report) -> None:
    """Which companies this person may report for, as Altinn sees it.

    A read, and the cheapest possible proof that
    ``altinn:accessmanagement/authorizedparties`` is actually granted: the scope
    is inert until Digdir grants it, and the failure without it is a 403 that
    names nothing. The count is reported rather than the list: a synthetic
    person can hold rights for a good many companies, and the interesting answer
    is whether the call is answered at all.

    Not a ``return`` on failure, and not fatal to the run: the list is a
    convenience in the setup form, and everything after this step works without
    it.
    """
    try:
        parties = await fetch_authorized_parties(altinn_token)
    except AltinnError as error:
        report.warn("altinn authorized parties", str(error))
        return
    reportable = [party for party in flatten(parties) if party.is_usable and party.is_organization]
    if not reportable:
        # Answered, so the scope is there. An empty list is a fact about the
        # person, not a fault: a synthetic person with no Altinn roles or
        # access packages has none.
        report.ok("altinn authorized parties", "answered, but this person holds no companies")
        return
    first = reportable[0]
    # Print both roles and Altinn 3 access packages (tilgangspakker) so live
    # diagnostics show how authorization survives the 2026-12-01 role cutoff.
    roles = ", ".join(first.authorized_roles) or "none"
    packages = ", ".join(first.authorized_access_packages) or "none"
    report.ok(
        "altinn authorized parties",
        f"{len(reportable)} companies, e.g. {first.name} ({first.orgnr})\n"
        f"roles: {roles}\n"
        f"access packages: {packages}",
    )


async def _check_fetch(
    settings: Settings,
    report: Report,
    login: GovernmentLogin,
    identifier: str,
    year: int,
    *,
    label: str,
) -> None:
    """Read one taxpayer's skattemelding with the logged-in person's token.

    The same call for a person and for an organisation, because it is the same
    call - only the identifier differs, and which of the two succeeds is the
    interesting part. A machine token gets SME-EKSTERN-005 here ("cannot check
    whether the logged-in user may represent the taxpayer"); a person's token
    answers it, for every organisation they hold Altinn rights for. Holding
    digdir:skattemelding makes no difference: verified without it 2026-10-09.
    """
    try:
        skattemelding = build_skattemelding_client(settings)
        content = await skattemelding.fetch(
            inntektsaar=year,
            identifier=identifier,
            variant="utkast",
            id_porten_token=login.access_token,
        )
    except SkatteetatenError as error:
        report.warn(label, f"{error}\n{_reading(str(error), identifier, year)}")
        return
    report.ok(label, f"utkast {year} for {identifier}: {len(content)} bytes of XML")


async def _check_skattemelding_validation(
    settings: Settings,
    report: Report,
    login: GovernmentLogin,
    orgnr: str,
    year: int,
    *,
    save_to: Path | None = None,
    submit: bool = False,
    last_day: date | None = None,
    payout: int | None = None,
) -> None:
    await check_skattemelding_validation(
        settings,
        report,
        login,
        orgnr,
        year,
        save_to=save_to,
        submit=submit,
        last_day=last_day,
        payout=payout,
        skattemelding_client_builder=build_skattemelding_client,
        id_porten_exchanger=exchange_id_porten_token,
    )


async def _check_mva_validation(
    settings: Settings,
    report: Report,
    login: GovernmentLogin,
    orgnr: str,
    *,
    save_to: Path | None = None,
    today: date | None = None,
) -> None:
    await check_mva_validation(
        settings,
        report,
        login,
        orgnr,
        save_to=save_to,
        today=today,
        mva_client_builder=build_mva_client,
    )


async def run(
    pid: str | None = None,
    year: int = _DEFAULT_INCOME_YEAR,
    org: str | None = None,
    mva_org: str | None = None,
    save_to: Path | None = None,
    skattemelding_org: str | None = None,
    submit: bool = False,
    last_day: date | None = None,
    payout: int | None = None,
) -> int:
    settings = get_settings()
    report = Report()
    print(f"Maskinporten: {settings.maskinporten_well_known_url}")
    print(f"Altinn:       {settings.altinn_platform_base_url}")
    print()

    if _check_configuration(settings, report) and _check_key(settings, report):
        token = await _check_maskinporten(settings, report)
        if token is not None:
            await _check_altinn(token, settings, report)
            await _check_skattemelding_scope(settings, report)
    await _check_idporten(settings, report)
    if pid is not None:
        await _check_person_chain(
            settings,
            report,
            pid,
            year,
            org,
            mva_org,
            save_to,
            skattemelding_org,
            submit,
            last_day=last_day,
            payout=payout,
        )

    print()
    if report.failed:
        print("Not working yet - fix the first failure above and run this again.")
        return 1
    if pid is None:
        print("The machine half of the chain works: token, exchange, instance APIs.")
        print("Add --person <synthetic fnr> to test the person-present half too.")
        return 0
    if report.warned:
        print("Every credential works. Something above answered, but not with what")
        print("was asked for - read the warnings before treating this as green.")
        return 0
    print("The whole chain works, for a machine and for a person.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m myntos.auth.digdir_check",
        description="Check the Digdir setup against the real services.",
    )
    parser.add_argument(
        "--person",
        metavar="FNR",
        help="a synthetic (Tenor) fodselsnummer to run a TestID login for, "
        "taking the check through the person-present half of the chain",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=_DEFAULT_INCOME_YEAR,
        help=f"income year to read the skattemelding for (default {_DEFAULT_INCOME_YEAR})",
    )
    parser.add_argument(
        "--org",
        metavar="ORGNR",
        help="an organisasjonsnummer to read the skattemelding for, as the "
        "--person given above. Needs that person to hold Altinn rights for the "
        "company - being daglig leder in Enhetsregisteret is enough",
    )
    parser.add_argument(
        "--mva",
        metavar="ORGNR",
        help="validate a Myntos-built MVA-melding for this organisasjonsnummer "
        "as the --person given above. Validation only: no Altinn instance is "
        "created and nothing is submitted",
    )
    parser.add_argument(
        "--skattemelding",
        metavar="ORGNR",
        help="validate the skattemelding for this aksjeselskap, with a Myntos-built "
        "næringsspesifikasjon from synthetic books, for --year, as the --person given "
        "above. Validation only: no Altinn instance is created and nothing is submitted",
    )
    parser.add_argument(
        "--submit",
        action="store_true",
        help="with --skattemelding, file the validated envelope through TT02's Altinn app "
        "and wait for Skatteetaten's answer. TT02 only, synthetic companies only: a "
        "submission is a filing even there",
    )
    parser.add_argument(
        "--opplost",
        metavar="DATE",
        type=date.fromisoformat,
        help="with --skattemelding, check the year as a wound-up company's last, ending on "
        "this day (ISO), filed early as a forhåndsfastsetting. Asks Skatteetaten to prepare "
        "the melding when it has none. TT02 only",
    )
    parser.add_argument(
        "--likvidasjonsvederlag",
        metavar="KRONER",
        type=int,
        default=0,
        help="with --opplost, what the shareholders were paid at the dissolution (default 0)",
    )
    parser.add_argument(
        "--save",
        metavar="DIR",
        type=Path,
        help="with --mva or --skattemelding, write what was sent and Skatteetaten's answer here",
    )
    args = parser.parse_args()
    if (args.mva is not None or args.skattemelding is not None) and args.person is None:
        parser.error("--mva and --skattemelding need --person: validation takes a person's login")
    if args.submit and args.skattemelding is None:
        parser.error("--submit files a skattemelding, so it needs --skattemelding")
    if args.opplost is not None and args.skattemelding is None:
        parser.error("--opplost is a skattemelding's last year, so it needs --skattemelding")
    return asyncio.run(
        run(
            args.person,
            args.year,
            args.org,
            args.mva,
            args.save,
            args.skattemelding,
            submit=args.submit,
            last_day=args.opplost,
            payout=args.likvidasjonsvederlag if args.opplost is not None else None,
        )
    )


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
