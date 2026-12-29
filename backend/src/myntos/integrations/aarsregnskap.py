"""Altinn 3 client for Brønnøysundregistrene Årsregnskap (RR-0002).

Targets Brønnøysundregistrene's Altinn 3 app ``brg/aarsregnskap-vanlig-202406``
(verified against live ``applicationmetadata`` on ``brg.apps.altinn.no`` and
``brg.apps.tt02.altinn.no``, 2026-11-28):

1. ``POST /instances`` with ``{"instanceOwner": {"organisationNumber": orgnr}}``
   auto-creates one ``Hovedskjema`` element and one ``Underskjema`` element.
2. ``PUT /instances/{party}/{guid}/data/{hovedskjema_id}`` uploads RR-0002 XML
   with ``Content-Type: application/xml``.
3. ``PUT /instances/{party}/{guid}/data/{underskjema_id}`` uploads RR-0002-U XML
   with ``Content-Type: application/xml``.
4. Optional ``POST /instances/{party}/{guid}/data?dataType=Vedlegg`` uploads
   PDF attachments (e.g., annual accounts + notes PDF or auditor's report).
5. ``GET /instances/{party}/{guid}/validate`` runs Brønnøysund's server-side
   validation rules.
6. ``PUT /instances/{party}/{guid}/process/next`` with ``{"action": "confirm"}``
   locks the instance and moves it from ``Utfylling`` to ``Signering``. Steps
   1-6 may use either an Altinn 3 systembruker token or an ID-porten token.
7. ``PUT /instances/{party}/{guid}/process/next`` with ``{"action": "sign"}``
   signs and automatically submits the annual accounts to Regnskapsregisteret.
   Step 7 **must** use a person's ID-porten-derived Altinn token (never a
   systembruker token), because the signature legally binds a fødselsnummer.
8. Once ``process.ended`` is true, ``ref-data-as-pdf`` (and ``signature`` if
   present) are downloaded for five-year archiving.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from myntos.core.urls import safe_https_url
from myntos.integrations.altinn.instances import (
    AltinnInstanceError,
    AppInstanceClient,
    Instance,
    InstanceRef,
)

logger = logging.getLogger(__name__)

# Data type names verified verbatim against brg/aarsregnskap-vanlig-202406 applicationmetadata.
DATA_TYPE_HOVEDSKJEMA = "Hovedskjema"
DATA_TYPE_UNDERSKJEMA = "Underskjema"
DATA_TYPE_VEDLEGG = "Vedlegg"
DATA_TYPE_RECEIPT_PDF = "ref-data-as-pdf"
DATA_TYPE_SIGNATURE = "signature"

# Process actions declared in brg/aarsregnskap-vanlig-202406 BPMN process.
ACTION_CONFIRM = "confirm"
ACTION_SIGN = "sign"

# Altinn 3 validation severity 1 = Error (blocks process transition).
SEVERITY_ERROR = 1

XML_CONTENT_TYPE = "application/xml"


class AarsregnskapClientError(Exception):
    """Brønnøysundregistrene's Altinn 3 app refused a step or could not be reached.

    Carries whatever instance and data ids were already created before failure
    so callers can persist a partial-failure record instead of losing track of
    a live Altinn instance.
    """

    def __init__(
        self,
        message: str,
        *,
        instance_id: str | None = None,
        hovedskjema_data_id: str | None = None,
        underskjema_data_id: str | None = None,
        portal_url: str | None = None,
        validation_issues: list[dict[str, Any]] | None = None,
        status_code: int | None = None,
        uncertain: bool = False,
    ) -> None:
        super().__init__(message)
        self.instance_id = instance_id
        self.hovedskjema_data_id = hovedskjema_data_id
        self.underskjema_data_id = underskjema_data_id
        self.portal_url = portal_url
        self.validation_issues = validation_issues or []
        self.status_code = status_code
        self.uncertain = uncertain


@dataclass(frozen=True)
class DownloadedArtifact:
    """One binary artifact fetched back from Altinn (receipt PDF or signature JSON)."""

    document_type: str
    external_document_id: str
    filename: str
    content_type: str
    content: bytes


@dataclass(frozen=True)
class InstanceStatusResult:
    """Current state of an RR-0002 instance after signing or status refresh."""

    ref: InstanceRef
    current_task: str | None
    process_ended: bool
    artifacts: tuple[DownloadedArtifact, ...]


def portal_url_for(app_url: str, ref: InstanceRef) -> str:
    """Direct Altinn 3 web UI link where a board member can review or sign the instance."""
    candidate = f"{app_url.rstrip('/')}/#/instance/{ref.path}"
    validated = safe_https_url(candidate)
    if validated is None:
        raise AarsregnskapClientError("Altinn app URL must use https://")
    return validated


def has_blocking_validation_errors(issues: list[dict[str, Any]]) -> bool:
    """Whether Brønnøysund's ``/validate`` returned any error-severity issue."""
    for issue in issues:
        severity = issue.get("severity")
        if severity == SEVERITY_ERROR or str(severity).lower() == "error":
            return True
    return False


class AarsregnskapClient:
    """High-level client for ``brg/aarsregnskap-vanlig-202406``."""

    def __init__(self, app_url: str) -> None:
        self._app_url = app_url.rstrip("/")
        self._apps = AppInstanceClient(self._app_url)

    @property
    def app_url(self) -> str:
        return self._app_url

    async def sign_and_submit(
        self,
        ref: InstanceRef,
        *,
        id_porten_altinn_token: str,
    ) -> InstanceStatusResult:
        """Sign and auto-submit an instance in ``Signering`` using an ID-porten Altinn token.

        Once ``process_next(action="sign")`` succeeds, the annual accounts are
        legally signed and submitted to Regnskapsregisteret. A subsequent
        failure fetching the updated instance or receipt PDF therefore does NOT
        raise: it preserves the signed result with empty ``artifacts`` so the
        caller commits ``signert`` and the receipt can be retrieved safely later
        via :meth:`fetch_status`.
        """
        try:
            signed = await self._apps.process_next(
                ref, token=id_porten_altinn_token, action=ACTION_SIGN
            )
        except AltinnInstanceError as err:
            raise AarsregnskapClientError(
                str(err),
                instance_id=ref.path,
                portal_url=portal_url_for(self._app_url, ref),
                status_code=err.status_code,
                uncertain=err.uncertain,
            ) from err

        current_task = signed.current_task
        process_ended = signed.process_ended
        artifacts: tuple[DownloadedArtifact, ...] = ()
        try:
            fetched = await self._apps.get_instance(ref, token=id_porten_altinn_token)
            process_ended = fetched.process_ended or signed.process_ended
            current_task = None if process_ended else (fetched.current_task or signed.current_task)
            artifacts = await self._download_receipts(fetched, token=id_porten_altinn_token)
        except AltinnInstanceError:
            logger.warning(
                "Årsregnskap receipt fetch failed after signing instance %s; "
                "preserving signed state for later status retry",
                ref.path,
                exc_info=True,
            )
        return InstanceStatusResult(
            ref=ref,
            current_task=current_task,
            process_ended=process_ended,
            artifacts=artifacts,
        )

    async def fetch_status(self, ref: InstanceRef, *, token: str) -> InstanceStatusResult:
        """Read current instance status and download receipt artifacts if ended."""
        try:
            fetched = await self._apps.get_instance(ref, token=token)
        except AltinnInstanceError as err:
            raise AarsregnskapClientError(
                str(err),
                instance_id=ref.path,
                portal_url=portal_url_for(self._app_url, ref),
                status_code=err.status_code,
                uncertain=err.uncertain,
            ) from err
        artifacts: tuple[DownloadedArtifact, ...] = ()
        if fetched.process_ended:
            artifacts = await self._download_receipts(fetched, token=token)
        return InstanceStatusResult(
            ref=ref,
            current_task=fetched.current_task,
            process_ended=fetched.process_ended,
            artifacts=artifacts,
        )

    async def _download_receipts(
        self, instance: Instance, *, token: str
    ) -> tuple[DownloadedArtifact, ...]:
        artifacts: list[DownloadedArtifact] = []
        for data_type, doc_type, default_name, default_ct in (
            (
                DATA_TYPE_RECEIPT_PDF,
                "kvittering_pdf",
                "kvittering-aarsregnskap.pdf",
                "application/pdf",
            ),
            (
                DATA_TYPE_SIGNATURE,
                "signatur_json",
                "signatur.json",
                "application/json",
            ),
        ):
            el = instance.element_of_type(data_type)
            if el is None:
                continue
            try:
                data = await self._apps.download_data(instance.ref, token=token, element_id=el.id)
            except AltinnInstanceError:
                logger.warning(
                    "Årsregnskap %s download failed for instance %s; preserving other artifacts",
                    doc_type,
                    instance.ref.path,
                    exc_info=True,
                )
                continue
            artifacts.append(
                DownloadedArtifact(
                    document_type=doc_type,
                    external_document_id=el.id,
                    filename=el.filename or default_name,
                    content_type=el.content_type or default_ct,
                    content=data,
                )
            )
        return tuple(artifacts)
