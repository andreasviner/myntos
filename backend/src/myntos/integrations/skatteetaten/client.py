"""Skatteetaten's skattemelding APIs (sluttbrukersystem).

Two API sets, one lifecycle (docs/integrations/skatteetaten.md):

**Skatteetatens-API**: REST over XML, authenticated with a Maskinporten token
on the ``skatteetaten:formueinntekt/skattemelding`` scope. Fetch the taxpayer's
current, draft or assessed skattemelding; validate a draft and get *beregnet
skatt* back with the result.

**Altinn3-API**: the submission itself, through the app
``skd/formueinntekt-skattemelding-v2``: create an instance, upload the base64
envelope, ``process/next`` twice, read the receipt.

The division of labour between machine and person is the part that must not
drift. A systembruker may fetch, validate, create the instance and upload; the
**final submission requires a person logged in with ID-porten**. That is why
:meth:`SkattemeldingClient.submit` takes an ID-porten-derived Altinn token as a
required argument instead of reaching for the machine token it could easily get
on its own; the signature is where the rule is visible, and a caller cannot
satisfy it without having actually put a person in front of the melding.

Two smaller edges, both documented and both easy to get wrong:

- The upload's content type is **``text/xml``**. Altinn's own documentation says
  ``application/xml``; Skatteetaten explicitly flags that as wrong.
- A personlig næringsdrivende files on their **fødselsnummer**, never on the
  business's orgnr, so the identifier is passed through as given and nothing
  here tries to normalise it into "the company number".

The XML itself is not built here: :mod:`myntos.skattemelding` builds the
næringsspesifikasjon from the ledger against the year's own XSDs, and wraps it
with the skattemelding in the envelope. This module carries the bytes and the
lifecycle.
"""

from __future__ import annotations

import base64
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, urlparse
from xml.parsers import expat

import httpx

from myntos.auth.maskinporten import TokenProvider, get_token_provider
from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_clark
from myntos.integrations._http_safety import make_http_client, scrub_fnr_text
from myntos.integrations.altinn.attachments import SKATTEMELDING_ATTACHMENT_RULES
from myntos.integrations.altinn.instances import (
    AppInstanceClient,
    DataElement,
    Instance,
    InstanceRef,
)
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    parse_json_decimal,
    send_bounded_request,
    strip_control_chars,
)

_MAX_SKATTEMELDING_RESPONSE_BYTES = 25 * 1024 * 1024

logger = logging.getLogger(__name__)

# The scope the skattemelding APIs check. Registered on the Maskinporten client
# but inert (the portal shows "Tilgang mangler") until Skatteetaten grants the
# organization access, in test as well as in production.
SCOPE = "skatteetaten:formueinntekt/skattemelding"

_IDENTIFIER_RE = re.compile(r"^(?:[0-9]{9}|[0-9]{11})$")
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_MAX_POLL_AFTER_SECONDS = 300


def _is_valid_job_id(value: str) -> bool:
    """Validate an async validation job id before interpolating it into a URL path."""
    return bool(_JOB_ID_RE.fullmatch(value)) and value != "." and ".." not in value


def _validate_identifier(identifier: str) -> str:
    """Validate a 9-digit orgnr or 11-digit fødselsnummer without normalising it."""
    if not _IDENTIFIER_RE.fullmatch(identifier):
        raise SkatteetatenError("ugyldig skattyter-identifikator (forventet 9 eller 11 siffer)")
    return identifier


# The Altinn data types of the app. Names, not guesses: an unknown dataType is a
# 400 from Altinn with no hint as to the right one. All three verified against
# the app's own metadata on 2026-08-24, which is the only authority:
#   GET {altinn_skattemelding_app_url}/api/v1/applicationmetadata
ENVELOPE_DATA_TYPE = "skattemeldingOgNaeringsspesifikasjon"
ATTACHMENT_DATA_TYPE = "skattemelding-vedlegg"

# Skatteetaten's answer to a submission - the validation result and, once
# processed, the receipt. Named "tilbakemelding" by the app, which matches
# nothing else in this module and is easy to look for under the wrong name.
FEEDBACK_DATA_TYPE = "tilbakemelding"

# Skatteetaten's flag, not Altinn's. See the module docstring.
XML_CONTENT_TYPE = "text/xml"

# The name Skatteetaten's guide gives the envelope on upload.
ENVELOPE_FILENAME = "skattemelding.xml"

# The process step an instance made with ``skalBekreftesAvRevisor`` waits in
# after the person's confirmation, until the revisor confirms.
REVISOR_TASK = "Task_2Revisor"

# And the opposite for Skatteetaten's own validation endpoint, which answers
# 415 "Content-Type 'text/xml' is not supported" to the Altinn type. Found the
# first time a skattemelding was validated live, in TT02 on 2026-10-21; the
# MVA validation was already sending this.
VALIDATION_CONTENT_TYPE = "application/xml"

_HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

# Which copy of the melding is being asked for. ``gjeldende`` (the current one)
# has no path segment of its own; the other two do.
Variant = Literal["gjeldende", "utkast", "fastsatt"]

# What ``klargjoerforhaandsfastsetting`` answers when it has prepared a melding
# (docs/api-v2 in Skatteetaten's repository, "Klargjør part for
# forhåndsfastsetting"). Its other statuses come back as a 400 with the same
# JSON shape, and are returned rather than raised: each one means something
# different to the person (PART_HAR_GJELDENDE, PART_HAR_UGYLDIG_STATUS_I_ER, …).
PREPARED = "OK"

_client = make_http_client(_HTTP_TIMEOUT)


_PID_RE = re.compile(r"(?<=/)[0-9]{11}(?=/|$)|(?<![0-9])[0-9]{11}(?![0-9])")
_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_XML_CODE_RE = re.compile(
    r"<(?:[A-Za-z0-9_-]+:)?kode>\s*([A-Za-z0-9._-]{1,64})\s*</", re.IGNORECASE
)


def _safe_error_code(raw: str) -> str | None:
    """Accept a short structured error code while rejecting 11-digit national IDs."""
    cleaned = raw.strip()
    if not _ERROR_CODE_RE.fullmatch(cleaned) or _PID_RE.search(cleaned):
        return None
    return cleaned


def _redact_path(path: str) -> str:
    """Mask any 11-digit fødselsnummer/D-nummer in a Skatteetaten API path."""
    return _PID_RE.sub("<redacted-id>", path)


def _extract_error_code(response: httpx.Response) -> str | None:
    """Extract a short, safe error code without quoting raw taxpayer response bodies."""
    try:
        body = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if isinstance(body, dict):
        for key in ("kode", "feilkode", "code", "errorCode", "status"):
            val = body.get(key)
            if isinstance(val, str):
                code = _safe_error_code(val)
                if code is not None:
                    return code
    match = _XML_CODE_RE.search(response.text[:2048])
    if match is not None:
        return _safe_error_code(match.group(1))
    return None


class SkatteetatenError(Exception):
    """Skatteetaten refused a request, or answered unusably.

    ``status_code`` is the HTTP status when Skatteetaten answered at all, so a
    caller can tell "no melding for this taxpayer yet" (403) from a fault
    without reading the message. ``refusal`` is the ``status`` a JSON refusal
    named (the klargjør calls answer 400 with one). ``error_code`` is a short
    structured error code if Skatteetaten returned one. Messages never carry
    11-digit taxpayer identifiers or raw error bodies.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        refusal: str | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.refusal = refusal
        self.error_code = error_code


class SkatteetatenNotConfiguredError(SkatteetatenError):
    """The deployment has no Skatteetaten base URL or Altinn app configured."""


@dataclass(frozen=True)
class ValidationResult:
    """What the validation endpoint answered.

    The XML is kept whole rather than parsed into fields. It carries the
    *beregnet skatt* and the individual findings, including the
    myndighetsfastsatt locks (``KanIkkeOverskriveMyndighetsfastsattVerdi``) that
    have to be shown to the user rather than worked around, and every one of
    those is a per-income-year schema this module has no business pinning down.
    """

    content: bytes
    content_type: str | None


AsyncJobState = Literal["pending", "running", "completed", "failed"]


@dataclass(frozen=True)
class AsyncValidationJob:
    """Handle returned by Skatteetaten's asynchronous validation endpoint (>10 MB)."""

    job_id: str
    status: AsyncJobState = "pending"
    poll_after_seconds: int | None = None


@dataclass(frozen=True)
class AsyncValidationStatus:
    """Current state of an asynchronous validation job at Skatteetaten."""

    job_id: str
    status: AsyncJobState
    result: ValidationResult | None = None
    error: str | None = None


def should_use_async(payload: bytes, *, settings: Settings | None = None) -> bool:
    """Return True when ``payload`` exceeds Skatteetaten's sync validation limit."""
    cfg = settings or get_settings()
    return len(payload) > cfg.skattemelding_async_threshold_bytes


@dataclass(frozen=True)
class SkattemeldingAnswer:
    """The instance after a submission, and Skatteetaten's answer on it when there is one."""

    instance: Instance
    element: DataElement | None
    content: bytes | None

    @property
    def waits_for_revisor(self) -> bool:
        return self.instance.current_task == REVISOR_TASK

    @property
    def outcome(self) -> tuple[str | None, str | None]:
        """Altinn's substatus, which Skatteetaten sets when it has processed the melding.

        Its label and its description, as Skatteetaten's own test notebook
        reads them (``status.substatus``). Kept as text: the values are
        Skatteetaten's to word, and nothing here branches on them.
        """
        status = self.instance.raw.get("status")
        substatus = status.get("substatus") if isinstance(status, dict) else None
        if not isinstance(substatus, dict):
            return None, None
        label, description = substatus.get("label"), substatus.get("description")
        return (
            strip_control_chars(label) if isinstance(label, str) else None,
            strip_control_chars(description) if isinstance(description, str) else None,
        )


class SkattemeldingClient:
    """The skattemelding lifecycle: fetch, validate, submit, receipt.

    ``token_provider`` is the Maskinporten provider used when a machine is
    acting. ``idporten_base_url`` is the same API on a different host, for when a
    person is: Skatteetaten serves these endpoints from two hosts, one per auth
    plane (``api-test.sits.no`` and ``idporten-api-test.sits.no`` in test), and
    presenting a token to the wrong one fails. Passing a person's token is
    therefore the same call against a different base URL, never the same URL with
    a different header.
    """

    def __init__(
        self,
        *,
        token_provider: TokenProvider,
        base_url: str,
        app: AppInstanceClient,
        idporten_base_url: str | None = None,
    ) -> None:
        self._token_provider = token_provider
        self._base_url = base_url.rstrip("/")
        self._idporten_base_url = (idporten_base_url or "").rstrip("/") or None
        self._app = app

    # --- Skatteetatens-API --------------------------------------------------------

    async def fetch(
        self,
        *,
        inntektsaar: int,
        identifier: str,
        variant: Variant = "gjeldende",
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> bytes:
        """Fetch a taxpayer's skattemelding for one income year.

        ``identifier`` is a fødselsnummer or an organisasjonsnummer depending on
        the taxpayer group, and is used exactly as given (see the module
        docstring on why nothing normalises it).

        Reading is one of the things a machine may do, so ``id_porten_token`` is
        optional here: pass it when the fetch is part of a flow a person is
        already logged into (sending the request to the ID-porten host), or pass
        ``systemuser_org`` + ``external_ref`` to authenticate with an approved
        Altinn 3 systembruker via Maskinporten.
        """
        safe_identifier = _validate_identifier(identifier)
        if variant not in ("gjeldende", "utkast", "fastsatt"):
            raise SkatteetatenError("ugyldig skattemelding-variant")
        path = f"/api/skattemelding/v2/{inntektsaar}/{safe_identifier}"
        if variant != "gjeldende":
            path = f"/api/skattemelding/v2/{variant}/{inntektsaar}/{safe_identifier}"
        response = await self._request(
            "GET",
            path,
            id_porten_token=id_porten_token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
        return response.content

    async def prepare_forhaandsfastsetting(
        self,
        *,
        inntektsaar: int,
        identifier: str,
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        """Ask Skatteetaten to prepare a melding for a forhåndsfastsetting, and say what it said.

        A company wound up during the year files that year before the
        ordinary assessment (skatteforvaltningsloven § 8-2), when Skatteetaten
        has no melding for it yet: ``GET`` answers 403 «Skatteplikt ikke
        registrert» until this is called. After ``OK`` the melding appears a
        little later (about 20 seconds in TT02, 2026-10-22), as an utkast that
        carries ``gjelderForhaandsfastsetting``. Calling it again is harmless.

        Returns Skatteetaten's ``status``: ``OK``, or the refusal it gave
        (``PART_HAR_GJELDENDE``, ``FORHAANDSFASTSETTING_ER_IKKE_STOETTET_FOR_INNTEKTSAAR``,
        ``PART_TYPE_ER_IKKE_STOETTET``, ``PART_HAR_UGYLDIG_STATUS_I_ER`` when
        Enhetsregisteret does not mark the company dissolved, ``UKJENT``).
        Accepts either a person's ID-porten token or an approved AS systembruker.
        """
        safe_identifier = _validate_identifier(identifier)
        path = (
            f"/api/skattemelding/v2/klargjoerforhaandsfastsetting/{inntektsaar}/{safe_identifier}"
        )
        try:
            response = await self._request(
                "POST",
                path,
                content_type="application/json",
                accept="application/json",
                id_porten_token=id_porten_token,
                systemuser_org=systemuser_org,
                external_ref=external_ref,
            )
        except SkatteetatenError as error:
            if error.refusal is not None:
                return error.refusal
            raise
        try:
            answer = parse_json_decimal(response)
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise SkatteetatenError(f"POST {_redact_path(path)}: the answer is not JSON") from error
        raw_status = answer.get("status") if isinstance(answer, dict) else None
        status = _safe_error_code(raw_status) if isinstance(raw_status, str) else None
        if status is None:
            raise SkatteetatenError(f"POST {_redact_path(path)}: the answer has no status")
        return status

    async def validate(
        self,
        *,
        inntektsaar: int,
        identifier: str,
        payload: bytes,
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> ValidationResult:
        """Validate a draft and read the result, which includes beregnet skatt.

        Always the step before a submission. It is also the only place some
        information appears at all (upersonlig skatteplikt comes back in the
        *valider* response and not in the fetch), so its answer is worth
        keeping, not just checking.
        """
        safe_identifier = _validate_identifier(identifier)
        response = await self._request(
            "POST",
            f"/api/skattemelding/v2/valider/{inntektsaar}/{safe_identifier}",
            content=payload,
            content_type=VALIDATION_CONTENT_TYPE,
            id_porten_token=id_porten_token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
        return ValidationResult(
            content=response.content,
            content_type=response.headers.get("content-type"),
        )

    async def validate_async_start(
        self,
        *,
        inntektsaar: int,
        identifier: str,
        payload: bytes,
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> AsyncValidationJob:
        """Start an asynchronous validation job for envelopes larger than 10 MB.

        Skatteetaten refuses synchronous ``POST /valider`` requests above the
        10 MB payload threshold and requires starting an asynchronous validation
        job instead. Accepts job IDs from JSON (``jobbId``/``jobId``/``id``),
        XML (``<jobbId>``/``<id>``), or the HTTP ``Location`` header.
        """
        safe_identifier = _validate_identifier(identifier)
        path = f"/api/skattemelding/v2/valider/asynkron/{inntektsaar}/{safe_identifier}"
        response = await self._request(
            "POST",
            path,
            content=payload,
            content_type=VALIDATION_CONTENT_TYPE,
            accept="application/json, application/xml",
            id_porten_token=id_porten_token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
        job_id = _extract_job_id(response)
        if not job_id:
            raise SkatteetatenError(
                f"POST {_redact_path(path)}: async validation response missing job id"
            )
        retry_after = response.headers.get("retry-after")
        retry_clean = retry_after.strip() if isinstance(retry_after, str) else ""
        poll_after: int | None = None
        if retry_clean.isascii() and retry_clean.isdigit():
            stripped_zeros = retry_clean.lstrip("0") or "0"
            if len(stripped_zeros) > 6:
                poll_after = _MAX_POLL_AFTER_SECONDS
            else:
                poll_after = max(1, min(int(stripped_zeros), _MAX_POLL_AFTER_SECONDS))
        return AsyncValidationJob(job_id=job_id, status="pending", poll_after_seconds=poll_after)

    async def validate_async_status(
        self,
        *,
        job_id: str,
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> AsyncValidationStatus:
        """Poll an asynchronous validation job and return its result once ready.

        Skatteetaten answers 202 (or JSON status ``pending``/``running``) while
        processing, and 200 with the standard XML validation response (or a
        JSON envelope carrying base64 XML or a completed status) when done.
        """
        safe_job_id = job_id.strip()
        if not _is_valid_job_id(safe_job_id):
            raise SkatteetatenError("invalid async validation job id")
        path = f"/api/skattemelding/v2/valider/asynkron/{quote(safe_job_id, safe='')}"
        response = await self._request(
            "GET",
            path,
            accept="application/xml, application/json",
            id_porten_token=id_porten_token,
            systemuser_org=systemuser_org,
            external_ref=external_ref,
        )
        ctype = (response.headers.get("content-type") or "").lower()
        if response.status_code == httpx.codes.ACCEPTED:
            return AsyncValidationStatus(job_id=safe_job_id, status="running")
        if "xml" in ctype or response.content.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(
            b"<"
        ):
            if not response.content.strip():
                raise SkatteetatenError(
                    f"GET {_redact_path(path)} returned empty body",
                    status_code=response.status_code,
                )
            return AsyncValidationStatus(
                job_id=safe_job_id,
                status="completed",
                result=ValidationResult(
                    content=response.content,
                    content_type=response.headers.get("content-type"),
                ),
            )
        try:
            body = parse_json_decimal(response)
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise SkatteetatenError(
                f"GET {_redact_path(path)}: unreadable async validation status"
            ) from error
        if not isinstance(body, dict):
            raise SkatteetatenError(
                f"GET {_redact_path(path)}: async validation status must be an object"
            )
        raw_status = (
            str(body.get("status") or body.get("tilstand") or body.get("state") or "running")
            .strip()
            .lower()
        )
        if raw_status in {"pending", "queued", "opprettet", "mottatt"}:
            return AsyncValidationStatus(job_id=safe_job_id, status="pending")
        if raw_status in {"running", "in_progress", "processing", "under_behandling", "paagaar"}:
            return AsyncValidationStatus(job_id=safe_job_id, status="running")
        if raw_status in {"failed", "error", "feilet", "avbrutt"}:
            err = body.get("feilmelding") or body.get("error") or body.get("message")
            clean_err = strip_control_chars(err).strip() if isinstance(err, str) else ""
            return AsyncValidationStatus(
                job_id=safe_job_id,
                status="failed",
                error=scrub_fnr_text(clean_err, limit=500) if clean_err else "validering feilet",
            )
        # Completed JSON payload: either embedded XML / base64 XML, or fetch /resultat.
        xml_bytes = _extract_async_xml(body)
        if xml_bytes is None:
            result_resp = await self._request(
                "GET",
                f"{path}/resultat",
                accept="application/xml",
                id_porten_token=id_porten_token,
                systemuser_org=systemuser_org,
                external_ref=external_ref,
            )
            if result_resp.status_code == httpx.codes.ACCEPTED:
                return AsyncValidationStatus(job_id=safe_job_id, status="running")
            if not result_resp.content.strip():
                raise SkatteetatenError(
                    f"GET {_redact_path(path)}/resultat returned empty body",
                    status_code=result_resp.status_code,
                )
            xml_bytes = result_resp.content
            result_ctype = result_resp.headers.get("content-type")
        else:
            result_ctype = "application/xml"
        return AsyncValidationStatus(
            job_id=safe_job_id,
            status="completed",
            result=ValidationResult(content=xml_bytes, content_type=result_ctype),
        )

    # --- Altinn3-API (submission) --------------------------------------------------

    async def create_instance(
        self,
        *,
        altinn_token: str,
        inntektsaar: int,
        organisation_number: str | None = None,
        person_number: str | None = None,
        skal_bekreftes_av_revisor: bool = False,
    ) -> Instance:
        """Create the Altinn instance the melding will be uploaded into.

        A machine token is enough here, and ``inntektsaar`` goes in as a
        ``dataValues`` entry because the app keys the melding on it and it cannot
        be corrected after the instance exists.

        ``skal_bekreftes_av_revisor`` gives the process its revisor step
        (``Task_2Revisor``), and has to be set here for the same reason: the
        step exists only on an instance made with it (docs/revisor in
        Skatteetaten's repository). It must agree with the
        næringsspesifikasjon's own ``skalBekreftesAvRevisor``; an instance with
        the step and a melding without the flag leaves the revisor nothing to
        confirm, and the opposite slips through to be caught in Skatteetaten's
        control. Sent as the string ``"true"``, like every value in Altinn's
        ``dataValues``, and left out when false, which is what an instance
        made without it means.
        """
        data_values = {"inntektsaar": str(inntektsaar)}
        if skal_bekreftes_av_revisor:
            data_values["skalBekreftesAvRevisor"] = "true"
        return await self._app.create_instance(
            token=altinn_token,
            organisation_number=organisation_number,
            person_number=person_number,
            data_values=data_values,
        )

    async def upload_envelope(
        self, ref: InstanceRef, *, altinn_token: str, envelope: bytes
    ) -> None:
        """Upload the base64 envelope holding melding and næringsspesifikasjon.

        One envelope, one data type, ``text/xml``, named ``skattemelding.xml``
        as Skatteetaten's guide names it (the header goes bare, see
        :func:`myntos.integrations.altinn.instances.content_disposition`). An
        envelope whose base64 næringsspesifikasjon exceeds 10 MB has to go
        through Skatteetaten's asynchronous job API instead; that path is not
        built yet, and the caller will see Altinn refuse the upload rather than
        a silent truncation.
        """
        await self._app.upload_data(
            ref,
            token=altinn_token,
            data_type=ENVELOPE_DATA_TYPE,
            content=envelope,
            content_type=XML_CONTENT_TYPE,
            filename=ENVELOPE_FILENAME,
        )

    async def submit(self, ref: InstanceRef, *, id_porten_altinn_token: str) -> Instance:
        """Submit the melding: the two ``process/next`` calls.

        The argument is named for what it has to be. Skatteetaten requires an
        ID-porten-logged-in person for the final submission of a skattemelding
        (Altinn resource ``app_skd_formueinntekt-skattemelding-v2``), so passing
        a machine token here is not a shortcut that happens to work; it is a
        submission Altinn will refuse, and the name is the warning.
        """
        return await self._app.complete_and_submit(ref, token=id_porten_altinn_token)

    async def confirm(self, ref: InstanceRef, *, id_porten_altinn_token: str) -> Instance:
        """The person's confirmation alone: one ``process/next``, for an instance with a revisor.

        On an instance made with ``skalBekreftesAvRevisor`` the second step is
        the revisor's (``Task_2Revisor``), who confirms in Skatteetaten's own
        viewer, so Myntos takes the instance as far as the person may and no
        further. The token is the person's, as for :meth:`submit`.
        """
        return await self._app.process_next(ref, token=id_porten_altinn_token)

    async def feedback(self, ref: InstanceRef, *, altinn_token: str) -> SkattemeldingAnswer:
        """Skatteetaten's answer to a submission, and where the instance has got to.

        ``content`` is ``None`` until Skatteetaten has processed the melding:
        the document appears some time after Altinn accepts the submission, so
        a caller asks again later, and the absence is not worth an exception.
        The instance comes back either way, because its process step says
        whether it still waits for the revisor, and Altinn's substatus says, in
        Skatteetaten's words, whether the melding was taken.
        """
        instance = await self._app.get_instance(ref, token=altinn_token)
        element = instance.element_of_type(FEEDBACK_DATA_TYPE)
        content = None
        if element is not None:
            content = await self._app.download_data(ref, token=altinn_token, element_id=element.id)
        return SkattemeldingAnswer(instance=instance, element=element, content=content)

    async def upload_attachments(
        self,
        ref: InstanceRef,
        *,
        altinn_token: str,
        files: list[tuple[str, bytes, str]],
    ) -> None:
        """Attach PDFs to the melding, within Altinn's limits.

        Optional, and a machine may do it: the attachments are documentation, not
        the melding. Each entry is ``(filename, content, content_type)``.
        Enforces ``SKATTEMELDING_ATTACHMENT_RULES`` and deduplicates filenames.
        """
        await self._app.upload_attachments(
            ref,
            token=altinn_token,
            data_type=ATTACHMENT_DATA_TYPE,
            files=files,
            rules=SKATTEMELDING_ATTACHMENT_RULES,
            deduplicate=True,
        )

    # --- HTTP ----------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        content: bytes | None = None,
        content_type: str | None = None,
        accept: str = "application/xml",
        id_porten_token: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> httpx.Response:
        """One call, on the host that matches the token it is authenticated with.

        The pairing of plane and host is the point: a Maskinporten token to the
        ID-porten host, or the other way round, is rejected by a service that has
        no reason to explain which of the two mistakes was made. When
        ``id_porten_token`` is ``None`` and ``systemuser_org`` is supplied, a
        Maskinporten systembruker token is requested for that organisation and
        ``external_ref`` against the Maskinporten host.
        """
        if id_porten_token is not None:
            if self._idporten_base_url is None:
                raise SkatteetatenNotConfiguredError(
                    "a person-authenticated call needs "
                    "SKATTEETATEN_IDPORTEN_API_BASE_URL. See "
                    "docs/integrations/skatteetaten.md."
                )
            base_url = self._idporten_base_url
            token = id_porten_token
        else:
            base_url = self._base_url
            if systemuser_org is not None:
                token = await self._token_provider.get_access_token(
                    (SCOPE,),
                    systemuser_org=systemuser_org,
                    external_ref=external_ref,
                )
            else:
                token = await self._token_provider.get_access_token((SCOPE,))

        headers = {"Authorization": f"Bearer {token}", "Accept": accept}
        if content_type is not None:
            headers["Content-Type"] = content_type
        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    method,
                    f"{base_url}{path}",
                    content=content,
                    headers=headers,
                    max_bytes=_MAX_SKATTEMELDING_RESPONSE_BYTES,
                )
            except ResponseTooLargeError as error:
                raise SkatteetatenError(
                    f"{method} {_redact_path(path)} response exceeded {error.max_bytes} bytes"
                ) from None
            except httpx.HTTPError as error:
                # Do not chain the raw httpx.HTTPError: its message embeds the
                # full request URL, which carries an ENK taxpayer's 11-digit
                # fødselsnummer and would bypass _redact_path in error logs.
                raise SkatteetatenError(
                    f"could not reach {base_url} ({type(error).__name__})"
                ) from None
        if not (200 <= response.status_code < 300):
            # The klargjør calls refuse with a 400 whose JSON names the reason;
            # kept on the error so the caller can return it as an answer.
            refusal = None
            if accept == "application/json" and response.status_code == httpx.codes.BAD_REQUEST:
                try:
                    body = parse_json_decimal(response)
                except (UnicodeDecodeError, ValueError, RecursionError):
                    body = None
                if isinstance(body, dict) and isinstance(body.get("status"), str):
                    refusal = _safe_error_code(body["status"])
            error_code = _extract_error_code(response)
            safe_path = _redact_path(path)
            suffix = f" ({error_code})" if error_code else ""
            raise SkatteetatenError(
                f"{method} {safe_path} failed ({response.status_code}){suffix}",
                status_code=response.status_code,
                refusal=refusal,
                error_code=error_code,
            )
        return response


def _extract_job_id(response: httpx.Response) -> str | None:
    """Extract an async validation job identifier from JSON, XML, or Location header."""
    try:
        body = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if isinstance(body, dict):
        for key in ("jobbId", "jobId", "job_id", "id", "referanse"):
            val = body.get(key)
            if isinstance(val, str):
                cand = val.strip()
                if _is_valid_job_id(cand):
                    return cand
    stripped_xml = response.content.removeprefix(b"\xef\xbb\xbf").lstrip()
    if stripped_xml.startswith(b"<"):
        try:
            root = parse_xml_clark(stripped_xml)
        except (DeclarationRefusedError, expat.ExpatError, ET.ParseError) as err:
            logger.warning(
                "Skatteetaten async validation job XML was unreadable (%s)", type(err).__name__
            )
            root = None
        if root is not None:
            for elem in root.iter():
                local = elem.tag.rsplit("}", 1)[-1].lower()
                if (
                    local in {"jobbid", "jobid", "id", "referanse"}
                    and elem.text
                    and _is_valid_job_id(elem.text.strip())
                ):
                    return elem.text.strip()
    location = response.headers.get("location")
    if isinstance(location, str) and location.strip():
        loc_path = urlparse(location.strip()).path
        tail = loc_path.rstrip("/").rsplit("/", 1)[-1].strip()
        if tail and _is_valid_job_id(tail):
            return tail
    return None


def _extract_async_xml(body: dict[str, object]) -> bytes | None:
    """Decode embedded XML (plain or base64) from a completed async job JSON payload."""
    for key in ("resultatXml", "resultXml", "xml", "resultat"):
        raw = body.get(key)
        if isinstance(raw, str) and raw.strip():
            stripped = raw.removeprefix("\ufeff").strip()
            if stripped.startswith("<"):
                return stripped.encode("utf-8")
            compact = "".join(stripped.split())
            try:
                decoded = base64.b64decode(compact, validate=True)
                if decoded.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
                    return decoded
            except ValueError:
                logger.warning(
                    "Skatteetaten async validation field %s was not valid base64 XML", key
                )
    return None


def build_client(settings: Settings | None = None) -> SkattemeldingClient:
    """The configured skattemelding client, or a readable error.

    Both halves have to be configured, because the lifecycle needs both: the
    REST base URL to fetch and validate, and the Altinn app URL to submit. A
    deployment with only one of them cannot complete a filing, and finding that
    out at the submit step is finding out too late.
    """
    settings = settings or get_settings()
    base_url = (settings.skatteetaten_api_base_url or "").strip()
    app_url = (settings.altinn_skattemelding_app_url or "").strip()
    if not base_url or not app_url:
        raise SkatteetatenNotConfiguredError(
            "the skattemelding integration needs SKATTEETATEN_API_BASE_URL and "
            "ALTINN_SKATTEMELDING_APP_URL. See docs/integrations/skatteetaten.md."
        )
    return SkattemeldingClient(
        token_provider=get_token_provider(),
        base_url=base_url,
        # Optional: only a flow that fetches or validates with a person logged in
        # needs it, and that flow says so by passing a token.
        idporten_base_url=(settings.skatteetaten_idporten_api_base_url or "").strip() or None,
        app=AppInstanceClient(app_url),
    )
