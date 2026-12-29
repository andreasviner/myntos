"""The Altinn 3 app instance API.

Every submission this system will ever make (MVA-melding, skattemelding,
årsregnskap) travels the same five steps through an Altinn 3 app:

1. create an instance, owned by the person or company the filing is for;
2. upload one or more data elements (the melding itself, then attachments);
3. ``PUT process/next`` to end the filling step;
4. ``PUT process/next`` **again** to submit (two calls, not one);
5. read the receipt back off the instance.

Only the app URL and the data-type names differ between them, so the mechanics
live here once and the domain-specific clients in
:mod:`myntos.integrations.skatteetaten` decide *what* is uploaded and *when* a
person has to be the one submitting.

Things this module is deliberate about, each of them a documented sharp edge:

- **``Content-Type: text/xml``**, not ``application/xml``, for Skatteetaten's
  XML data types. Altinn's own documentation says otherwise and Skatteetaten
  explicitly flags that as wrong, so the content type is the caller's to state
  and is never guessed from the bytes.
- **Two ``process/next`` calls.** One completes the filling step, the second
  submits. Stopping after the first leaves an instance that looks finished and
  has been submitted to nobody, which is the kind of thing a user discovers from
  a missed deadline.
- **The instance id is ``{party}/{guid}``**, a pair, and every subsequent URL is
  built from both halves. :class:`InstanceRef` keeps them together so a call
  cannot be made with one and a guess at the other.

Nothing here decides who may submit. The Altinn token passed in carries that:
a machine token can create and fill, and only an ID-porten-derived one can
submit an MVA-melding or a skattemelding (docs/integrations/mva.md). The type
system cannot enforce that; the call sites say which token they are using, and
the domain clients ask for the right one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    make_http_client,
    safe_path_segment,
    scrub_fnr_text,
    send_bounded_request,
)
from myntos.integrations.altinn.attachments import (
    DEFAULT_ALTINN_RULES,
    DEFAULT_MAX_ATTACHMENT_BYTES,
    DEFAULT_MAX_ATTACHMENTS,
    AltinnAttachmentError,
    AttachmentRules,
    rfc5987_content_disposition,
    validate_and_prepare_attachments,
)

# A melding with attachments is a slow upload against a service that is not
# fast; the read timeout has to be generous or a working submission fails on the
# clock. The connect timeout stays short: an unreachable Altinn should say so.
_HTTP_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

# Altinn's attachment rules, as documented for the MVA app: 57 files, 25 MB
# each, and duplicate filenames within one instance are rejected. Checked here
# rather than discovered from a 400 halfway through an upload set.
MAX_ATTACHMENTS = DEFAULT_MAX_ATTACHMENTS
MAX_ATTACHMENT_BYTES = DEFAULT_MAX_ATTACHMENT_BYTES
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024  # 25 MiB cap for Altinn receipts/validation data elements.
_MAX_JSON_RESPONSE_BYTES = 10 * 1024 * 1024

# Altinn instance ids are "{instanceOwnerPartyId}/{guid}". Parsed rather than
# split blindly so a surprising id is an error here, not a malformed URL later.
_INSTANCE_ID = re.compile(r"^(?P<party>\d+)/(?P<guid>[0-9a-fA-F-]{36})$", re.ASCII)

_client = make_http_client(_HTTP_TIMEOUT)


class AltinnInstanceError(Exception):
    """An Altinn 3 app rejected a request, or answered unusably."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        uncertain: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.uncertain = uncertain


@dataclass(frozen=True)
class InstanceRef:
    """Where an instance lives: the owning party and the instance's own id."""

    party_id: int
    instance_guid: str

    @property
    def path(self) -> str:
        return f"{self.party_id}/{self.instance_guid}"

    @classmethod
    def parse(cls, instance_id: str) -> InstanceRef:
        match = _INSTANCE_ID.match(instance_id.strip())
        if match is None:
            raise AltinnInstanceError(f"'{instance_id}' is not an Altinn instance id")
        return cls(party_id=int(match["party"]), instance_guid=match["guid"])


@dataclass(frozen=True)
class DataElement:
    """One uploaded document on an instance."""

    id: str
    data_type: str
    content_type: str | None
    size: int | None
    filename: str | None


@dataclass(frozen=True)
class Instance:
    """An instance as the app describes it, reduced to what we act on."""

    ref: InstanceRef
    data: tuple[DataElement, ...]
    # The current process step ("data", "confirmation", …) and task. Absent once
    # the process has ended, which is how a submitted instance is recognised.
    current_task: str | None
    process_ended: bool
    raw: dict[str, Any]

    def element_of_type(self, data_type: str) -> DataElement | None:
        """The first data element of ``data_type``, if the instance has one."""
        for element in self.data:
            if element.data_type == data_type:
                return element
        return None


class AppInstanceClient:
    """One Altinn 3 app, addressed by its absolute URL.

    ``app_url`` is the whole thing (``https://skd.apps.tt02.altinn.no/skd/
    formueinntekt-skattemelding-v2``), because the host and the app id both
    differ between test and production, and splitting them into pieces to
    reassemble invites a mismatched pair.
    """

    def __init__(self, app_url: str) -> None:
        self._base = app_url.rstrip("/")

    @property
    def app_url(self) -> str:
        return self._base

    async def create_instance(
        self,
        *,
        token: str,
        organisation_number: str | None = None,
        person_number: str | None = None,
        data_values: dict[str, str] | None = None,
    ) -> Instance:
        """Create an instance owned by a company or a person.

        Exactly one owner, and which one is not a detail: a personlig
        næringsdrivende files the skattemelding on a **fødselsnummer** even when
        the business has an orgnr, so passing both would let a caller submit a
        correct melding against the wrong taxpayer.

        ``data_values`` carries the app's own metadata (``inntektsaar`` for the
        skattemelding app, for instance), which some apps require at creation
        and cannot be set afterwards.
        """
        if bool(organisation_number) == bool(person_number):
            raise AltinnInstanceError(
                "an instance is owned by either an organisasjonsnummer or a "
                "fødselsnummer: give exactly one"
            )
        owner: dict[str, str] = (
            {"organisationNumber": organisation_number}
            if organisation_number
            else {"personNumber": str(person_number)}
        )
        body: dict[str, Any] = {"instanceOwner": owner}
        if data_values:
            body["dataValues"] = data_values

        payload = await self._request(
            "POST",
            "/instances",
            token=token,
            json=body,
            expected=(httpx.codes.CREATED, httpx.codes.OK),
        )
        return _instance_from(payload)

    async def upload_data(
        self,
        ref: InstanceRef,
        *,
        token: str,
        data_type: str,
        content: bytes,
        content_type: str,
        filename: str | None = None,
    ) -> DataElement:
        """Upload one data element to an instance.

        ``content_type`` is required rather than inferred (see this module's
        docstring on ``text/xml``).
        """
        # Altinn requires Content-Disposition on every upload, named or not:
        # without it the answer is 400 "The request must include a
        # Content-Disposition header", which reads like a problem with the body.
        # It also reads the filename off this header and rejects duplicates
        # within an instance, so an unnamed upload still needs a stable name.
        headers = {
            "Content-Type": content_type,
            "Content-Disposition": content_disposition(
                filename or _default_filename(data_type, content_type)
            ),
        }
        payload = await self._request(
            "POST",
            f"/instances/{ref.path}/data",
            token=token,
            params={"dataType": data_type},
            content=content,
            headers=headers,
            expected=(httpx.codes.CREATED, httpx.codes.OK),
        )
        return _element_from(payload)

    async def replace_data(
        self,
        ref: InstanceRef,
        *,
        token: str,
        element_id: str,
        content: bytes,
        content_type: str,
        filename: str,
    ) -> DataElement:
        """Overwrite a data element the app created along with the instance.

        Some apps create a data element at instantiation and expect it to be
        *filled*, not added: the MVA app makes its ``mvaMeldingInnsending``
        envelope this way, and a second one POSTed beside it is refused, because
        the data type allows exactly one. Skatteetaten's guide says PUT for that
        element and POST for everything else.
        """
        safe_element = safe_path_segment(
            element_id, label="data element id", error_cls=AltinnInstanceError
        )
        payload = await self._request(
            "PUT",
            f"/instances/{ref.path}/data/{safe_element}",
            token=token,
            content=content,
            headers={
                "Content-Type": content_type,
                "Content-Disposition": content_disposition(filename),
            },
            expected=(httpx.codes.OK, httpx.codes.CREATED),
        )
        return _element_from(payload)

    async def upload_attachments(
        self,
        ref: InstanceRef,
        *,
        token: str,
        data_type: str,
        files: list[tuple[str, bytes, str]],
        rules: AttachmentRules = DEFAULT_ALTINN_RULES,
        deduplicate: bool = False,
    ) -> list[DataElement]:
        """Upload several attachments, checking Altinn's limits first.

        The count, the per-file size, extensions, MIME types and filename
        uniqueness are all checked via :mod:`myntos.integrations.altinn.attachments`
        before the first byte is sent: a submission that fails on file forty of
        fifty-seven leaves an instance in a state someone has to go and
        understand, and every one of these is knowable in advance.
        """
        try:
            prepared = validate_and_prepare_attachments(files, rules=rules, deduplicate=deduplicate)
        except AltinnAttachmentError as error:
            raise AltinnInstanceError(str(error)) from error

        uploaded: list[DataElement] = []
        for item in prepared:
            uploaded.append(
                await self.upload_data(
                    ref,
                    token=token,
                    data_type=data_type,
                    content=item.content,
                    content_type=item.content_type,
                    filename=item.filename,
                )
            )
        return uploaded

    async def process_next(
        self, ref: InstanceRef, *, token: str, action: str | None = None
    ) -> Instance:
        """Advance the instance one process step.

        Called twice to submit Skatteetaten apps (with no body): once to
        complete filling, once to submit. Apps with ``processActions`` enabled
        (such as Brønnøysundregistrene's RR-0002) require an explicit
        ``{"action": "confirm" | "sign" | "reject"}`` body.
        """
        body = {"action": action} if action is not None else None
        payload = await self._request(
            "PUT", f"/instances/{ref.path}/process/next", token=token, json=body
        )
        return _instance_from(payload, fallback=ref)

    async def validate_instance(self, ref: InstanceRef, *, token: str) -> list[dict[str, Any]]:
        """Run server-side validation on an instance before locking or signing."""
        response = await self._send("GET", f"/instances/{ref.path}/validate", token=token)
        if response.status_code != httpx.codes.OK:
            raise AltinnInstanceError(
                f"GET /instances/{ref.path}/validate failed ({response.status_code}): "
                f"{scrub_fnr_text(response.text)}",
                status_code=response.status_code,
                uncertain=response.status_code >= 500,
            )
        try:
            payload = response.json()
        except ValueError as error:
            raise AltinnInstanceError(
                f"GET /instances/{ref.path}/validate did not answer with JSON"
            ) from error
        if not isinstance(payload, list):
            raise AltinnInstanceError(
                f"GET /instances/{ref.path}/validate answered with unexpected JSON"
            )
        return [item for item in payload if isinstance(item, dict)]

    async def complete_and_submit(self, ref: InstanceRef, *, token: str) -> Instance:
        """Complete the filling step and submit: the two ``process/next`` calls.

        The token this is called with decides who is submitting, and for an
        MVA-melding or a skattemelding that has to be a person's
        (ID-porten-derived) Altinn token. Nothing here can check that; the
        callers in :mod:`myntos.integrations.skatteetaten` are where the rule
        is stated and kept.
        """
        await self.process_next(ref, token=token)
        return await self.process_next(ref, token=token)

    async def get_instance(self, ref: InstanceRef, *, token: str) -> Instance:
        """Read an instance back, to see its process state and data elements."""
        payload = await self._request("GET", f"/instances/{ref.path}", token=token)
        return _instance_from(payload, fallback=ref)

    async def download_data(
        self,
        ref: InstanceRef,
        *,
        token: str,
        element_id: str,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> bytes:
        """Stream-download one data element's bytes with a hard byte ceiling."""
        safe_element = safe_path_segment(
            element_id, label="data element id", error_cls=AltinnInstanceError
        )
        path = f"/instances/{ref.path}/data/{safe_element}"
        headers = {"Authorization": f"Bearer {token}", "Accept": "*/*"}
        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    "GET",
                    f"{self._base}{path}",
                    max_bytes=max_bytes,
                    headers=headers,
                )
            except ResponseTooLargeError as error:
                if error.status_code == httpx.codes.OK:
                    raise AltinnInstanceError(
                        f"data element {element_id} exceeded {max_bytes} bytes"
                    ) from error
                raise AltinnInstanceError(
                    f"could not download data element {element_id} ({error.status_code})",
                    status_code=error.status_code,
                ) from error
            except httpx.HTTPError as error:
                raise AltinnInstanceError(
                    f"could not reach {self._base}",
                    status_code=None,
                    uncertain=True,
                ) from error
        if response.status_code != httpx.codes.OK:
            raise AltinnInstanceError(
                f"could not download data element {element_id} ({response.status_code})",
                status_code=response.status_code,
            )
        return response.content

    # --- HTTP ---------------------------------------------------------------------

    async def _send(
        self,
        method: str,
        path: str,
        *,
        token: str,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        request_headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        request_headers.update(headers or {})
        async with _client() as http:
            try:
                return await send_bounded_request(
                    http,
                    method,
                    f"{self._base}{path}",
                    max_bytes=_MAX_JSON_RESPONSE_BYTES,
                    params=params,
                    json=json,
                    content=content,
                    headers=request_headers,
                )
            except ResponseTooLargeError as error:
                raise AltinnInstanceError(
                    f"{method} {path} response exceeded {error.max_bytes} bytes",
                    status_code=error.status_code,
                    uncertain=True,
                ) from error
            except httpx.HTTPError as error:
                raise AltinnInstanceError(
                    f"could not reach {self._base}",
                    status_code=None,
                    uncertain=True,
                ) from error

    async def _request(
        self,
        method: str,
        path: str,
        *,
        token: str,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        expected: tuple[int, ...] = (httpx.codes.OK,),
    ) -> dict[str, Any]:
        response = await self._send(
            method, path, token=token, params=params, json=json, content=content, headers=headers
        )
        if response.status_code not in expected:
            # Altinn's problem details name the validation rule that failed, and
            # that is the difference between a fixable melding and a mystery.
            raise AltinnInstanceError(
                f"{method} {path} failed ({response.status_code}): {scrub_fnr_text(response.text)}",
                status_code=response.status_code,
                uncertain=response.status_code >= 500,
            )
        try:
            payload = response.json()
        except ValueError as error:
            raise AltinnInstanceError(
                f"{method} {path} did not answer with JSON",
                status_code=response.status_code,
                uncertain=True,
            ) from error
        if not isinstance(payload, dict):
            raise AltinnInstanceError(
                f"{method} {path} answered with unexpected JSON",
                status_code=response.status_code,
                uncertain=True,
            )
        return payload


# Extensions for the content types these apps actually accept. A data element
# with no filename still needs one, and Altinn shows it to a human in the portal,
# so the data type is a better name than anything generated.
_EXTENSIONS = {
    "text/xml": ".xml",
    "application/xml": ".xml",
    "application/pdf": ".pdf",
    "application/json": ".json",
}


def content_disposition(filename: str) -> str:
    """``attachment; filename=…``, bare where the name allows it and RFC 5987 when needed."""
    return rfc5987_content_disposition(filename)


def _default_filename(data_type: str, content_type: str) -> str:
    """A filename for an upload whose caller did not name one."""
    media_type = content_type.split(";", maxsplit=1)[0].strip().lower()
    return f"{data_type}{_EXTENSIONS.get(media_type, '')}"


def _element_from(payload: dict[str, Any]) -> DataElement:
    element_id = payload.get("id")
    data_type = payload.get("dataType")
    if not isinstance(element_id, str) or not isinstance(data_type, str):
        raise AltinnInstanceError("Altinn described a data element without an id or type")
    size = payload.get("size")
    return DataElement(
        id=element_id,
        data_type=data_type,
        content_type=payload.get("contentType"),
        size=size if isinstance(size, int) and not isinstance(size, bool) else None,
        filename=payload.get("filename"),
    )


def _instance_from(payload: dict[str, Any], *, fallback: InstanceRef | None = None) -> Instance:
    """Read an instance description.

    ``process/next`` answers with the process state rather than the whole
    instance in some app versions, so the reference we already had is used when
    the answer does not repeat it: losing track of the instance id at the
    submit step would be the worst possible moment for it.
    """
    instance_id = payload.get("id")
    if isinstance(instance_id, str) and _INSTANCE_ID.match(instance_id.strip()):
        ref = InstanceRef.parse(instance_id)
    elif fallback is not None:
        ref = fallback
    else:
        raise AltinnInstanceError("Altinn created an instance without a usable id")

    raw_data = payload.get("data")
    elements: list[DataElement] = []
    if isinstance(raw_data, list):
        elements.extend(_element_from(entry) for entry in raw_data if isinstance(entry, dict))

    process = payload.get("process")
    process = process if isinstance(process, dict) else {}
    current = process.get("currentTask")
    current = current if isinstance(current, dict) else {}
    task = current.get("elementId")

    return Instance(
        ref=ref,
        data=tuple(elements),
        current_task=task if isinstance(task, str) else None,
        # An ended process is how a submitted instance is told from a filled
        # one: the receipt arrives afterwards, and only then.
        process_ended=bool(process.get("ended")),
        raw=payload,
    )
