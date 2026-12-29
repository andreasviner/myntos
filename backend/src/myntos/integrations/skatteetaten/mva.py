"""The MVA-melding submission channel.

The melding itself (a list of ``MvaSpesifikasjonslinje`` grouped from the
ledger's SAF-T VAT codes) is built in the MVA milestone
(docs/integrations/mva.md, ROADMAP phase 4). This module is the channel it
travels: validate, then instance, then the two ``process/next`` calls, then the
three documents that come back and have to be kept.

**Everything here needs a person.** Validation takes the ID-porten scope
``skatteetaten:mvameldingvalidering``, and Maskinporten is accepted only for the
MVA read and information APIs. Everything after validation goes through the
Altinn app on the token exchanged from the same login, which needs
``altinn:instances.read`` and ``altinn:instances.write`` and nothing from
Skatteetaten. The scope that used to be named for it,
``skatteetaten:mvameldinginnsending``, is retired on Skatteetaten's own
instruction (docs/integrations/mva.md, scope audit), and asking for it now fails
the whole ID-porten login with ``invalid_scope``. A raw ID-porten token against
the app answers 401, which is the confusing symptom of a missing exchange rather
than a permissions problem.

**Three documents, all of them worth keeping.** Once the process has ended the
instance carries a ``valideringsresultat`` (XML), a ``betalingsinformasjon``
(XML, and it holds the payment KID), and a ``kvittering`` (PDF). They are
retrieved together by :meth:`MvaMeldingClient.feedback` because they belong
together: filed with the period's bilag, they are what documents the filing
afterwards. A submitted melding whose receipt was never fetched is a filing
nobody can show.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import make_http_client, scrub_fnr_text
from myntos.integrations.altinn.attachments import MVA_ATTACHMENT_RULES
from myntos.integrations.altinn.instances import (
    AppInstanceClient,
    Instance,
    InstanceRef,
)
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    send_bounded_request,
    strip_control_chars,
)

_MAX_VALIDATION_RESPONSE_BYTES = 10 * 1024 * 1024

# The app's data types. The metadata element goes up first: it names the
# taxpayer, the period, the category and the innsendingstype, and the melding is
# read in the light of it.
# The four data types, taken from the app's own applicationmetadata on
# 2026-08-24 rather than from documentation. Two of these were previously
# guessed and wrong; a wrong dataType is a 400 at upload time, so if the app
# version ever changes, re-read the metadata instead of adjusting by feel:
#   GET {altinn_mva_app_url}/api/v1/applicationmetadata
METADATA_DATA_TYPE = "no.skatteetaten.fastsetting.avgift.mva.mvameldinginnsending.v1.0"
MELDING_DATA_TYPE = "mvamelding"
ATTACHMENT_DATA_TYPE = "binaerVedlegg"

# Two different XML media types, and not interchangeably. The Altinn data
# uploads want text/xml; Skatteetaten's validation endpoint documents
# application/xml for itself. One constant used to serve both, which meant
# the validation call sent the wrong one:
#   https://skatteetaten.github.io/mva-meldingen/documentation/api/
XML_CONTENT_TYPE = "text/xml"
VALIDATION_CONTENT_TYPE = "application/xml"
# And a third case: the envelope is PUT into the element the app created, and
# Skatteetaten's guide shows application/xml for that one call.
ENVELOPE_CONTENT_TYPE = "application/xml"

# The names the two XML documents go up under. Altinn rejects duplicate
# filenames within an instance, and the envelope's vedlegg list has to name the
# melding's file, so both are fixed rather than generated.
ENVELOPE_FILENAME = "konvolutt.xml"
MELDING_FILENAME = "mva-melding.xml"

# The three documents to persist with the period's bilag once the process ends.
FEEDBACK_DATA_TYPES = ("valideringsresultat", "betalingsinformasjon", "kvittering")

_VALIDATION_PATH = "/api/mva/grensesnittstoette/mva-melding/valider"

_HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

_client = make_http_client(_HTTP_TIMEOUT)


class MvaError(Exception):
    """The MVA validation API or its Altinn app refused a request."""


class MvaNotConfiguredError(MvaError):
    """The deployment has no MVA validation URL or Altinn app configured."""


@dataclass(frozen=True)
class MvaValidation:
    """The validation API's answer, kept whole.

    Not parsed into a verdict here: validation compares ``grunnlag * sats``
    against ``merverdiavgift`` under its own tolerance rules and reports per-line
    findings, and the user has to see those findings: the melding must be shown
    in full and actively confirmed before anything is submitted.
    """

    content: bytes
    content_type: str | None


@dataclass(frozen=True)
class MvaFeedback:
    """What came back after a submission, by data type."""

    instance: Instance
    documents: dict[str, bytes]

    @property
    def is_complete(self) -> bool:
        """Whether every document a filed melding should have has arrived."""
        return all(name in self.documents for name in FEEDBACK_DATA_TYPES)


class MvaMeldingClient:
    """Validation and submission of the MVA-melding, person present throughout."""

    def __init__(self, *, validation_base_url: str, app: AppInstanceClient) -> None:
        self._validation_base_url = validation_base_url.rstrip("/")
        self._app = app

    async def validate(self, melding: bytes, *, id_porten_token: str) -> MvaValidation:
        """Validate the melding XML. Always the first step, never skipped.

        The validation API takes the ID-porten access token directly: it is
        Skatteetaten's own endpoint rather than an Altinn app, so no exchange is
        involved here.
        """
        headers = {
            "Authorization": f"Bearer {id_porten_token}",
            "Content-Type": VALIDATION_CONTENT_TYPE,
            "Accept": "application/xml",
        }
        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    "POST",
                    f"{self._validation_base_url}{_VALIDATION_PATH}",
                    content=melding,
                    headers=headers,
                    max_bytes=_MAX_VALIDATION_RESPONSE_BYTES,
                )
            except ResponseTooLargeError as error:
                raise MvaError(
                    f"the MVA validation API response exceeded {error.max_bytes} bytes"
                ) from error
            except httpx.HTTPError as error:
                raise MvaError(
                    f"could not reach the MVA validation API at {self._validation_base_url}"
                ) from error
        if not (200 <= response.status_code < 300):
            raise MvaError(
                f"the MVA validation API refused the melding "
                f"({response.status_code}): {scrub_fnr_text(strip_control_chars(response.text))}"
            )
        return MvaValidation(
            content=response.content,
            content_type=response.headers.get("content-type"),
        )

    async def create_instance(
        self,
        *,
        altinn_token: str,
        organisation_number: str | None = None,
        person_number: str | None = None,
    ) -> Instance:
        """Create the Altinn instance for one period's melding."""
        return await self._app.create_instance(
            token=altinn_token,
            organisation_number=organisation_number,
            person_number=person_number,
        )

    async def upload_melding(
        self,
        instance: Instance,
        *,
        altinn_token: str,
        metadata: bytes,
        melding: bytes,
    ) -> None:
        """Fill in the envelope, then upload the melding, in that order.

        The order is the app's: ``mvaMeldingInnsending`` states who is filing,
        for which period, in which category and as which innsendingstype, and the
        melding is interpreted against it.

        The envelope is **replaced**, not uploaded. The app creates it, empty,
        together with the instance, and its data type allows exactly one; a POST
        beside it is refused. Taking the :class:`Instance` rather than a bare
        reference is what lets this find the element to overwrite. Only if the
        app did not create one, which no version seen so far does, is it
        uploaded instead.
        """
        existing = instance.element_of_type(METADATA_DATA_TYPE)
        if existing is not None:
            await self._app.replace_data(
                instance.ref,
                token=altinn_token,
                element_id=existing.id,
                content=metadata,
                content_type=ENVELOPE_CONTENT_TYPE,
                filename=ENVELOPE_FILENAME,
            )
        else:
            await self._app.upload_data(
                instance.ref,
                token=altinn_token,
                data_type=METADATA_DATA_TYPE,
                content=metadata,
                content_type=XML_CONTENT_TYPE,
                filename=ENVELOPE_FILENAME,
            )
        await self._app.upload_data(
            instance.ref,
            token=altinn_token,
            data_type=MELDING_DATA_TYPE,
            content=melding,
            content_type=XML_CONTENT_TYPE,
            filename=MELDING_FILENAME,
        )

    async def upload_attachments(
        self,
        ref: InstanceRef,
        *,
        altinn_token: str,
        files: list[tuple[str, bytes, str]],
    ) -> None:
        """Attach documents to the melding, sanitizing and deduplicating filenames."""
        await self._app.upload_attachments(
            ref,
            token=altinn_token,
            data_type=ATTACHMENT_DATA_TYPE,
            files=files,
            rules=MVA_ATTACHMENT_RULES,
            deduplicate=True,
        )

    async def submit(self, ref: InstanceRef, *, id_porten_altinn_token: str) -> Instance:
        """Submit the melding: the two ``process/next`` calls.

        Named for the token it must be given: the Altinn token exchanged from a
        person's ID-porten login. This is the point the user's confirmation
        authorises, and the point after which the melding is filed.
        """
        return await self._app.complete_and_submit(ref, token=id_porten_altinn_token)

    async def feedback(self, ref: InstanceRef, *, altinn_token: str) -> MvaFeedback:
        """Fetch whichever of the three receipt documents have arrived.

        Called until :attr:`MvaFeedback.is_complete`; Skatteetaten processes the
        submission after Altinn has accepted it, so an empty answer right after
        submitting is the normal case and not a failure.
        """
        instance = await self._app.get_instance(ref, token=altinn_token)
        documents: dict[str, bytes] = {}
        for data_type in FEEDBACK_DATA_TYPES:
            element = instance.element_of_type(data_type)
            if element is None:
                continue
            documents[data_type] = await self._app.download_data(
                ref, token=altinn_token, element_id=element.id
            )
        return MvaFeedback(instance=instance, documents=documents)


def build_client(settings: Settings | None = None) -> MvaMeldingClient:
    """The configured MVA client, or a readable error."""
    settings = settings or get_settings()
    validation_url = (settings.skatteetaten_mva_api_base_url or "").strip()
    app_url = (settings.altinn_mva_app_url or "").strip()
    if not validation_url or not app_url:
        raise MvaNotConfiguredError(
            "the MVA integration needs SKATTEETATEN_MVA_API_BASE_URL and "
            "ALTINN_MVA_APP_URL. See docs/integrations/mva.md."
        )
    return MvaMeldingClient(
        validation_base_url=validation_url,
        app=AppInstanceClient(app_url),
    )
