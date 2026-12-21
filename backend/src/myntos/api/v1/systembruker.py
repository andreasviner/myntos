"""Altinn 3 systembruker endpoints: check status, request approval, and refresh.

A systembruker authorizes Myntos to call machine-to-machine Skatteetaten APIs
(such as Aksjonærregisteroppgaven RF-1086) on a company's behalf without a
person re-authenticating through ID-porten on every call. The company's own
representative approves the request in Altinn's access-management portal via
``confirm_url``; Myntos cannot approve on their behalf.

``GET /companies/{company_id}/altinn/systembruker`` is open to agent keys
(``KEY_READ``) so an agent preparing RF-1086 can tell whether the company has
approved a system user yet. Creating and refreshing a system-user request are
closed to keys (``_GOVERNMENT``), because granting Myntos authority in Altinn
is the company administrator's own act.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession
from myntos.api.v1.companies_register import _refresh as refresh_company_register
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.auth.rate_limit import check_system_user_rate_limit
from myntos.core.config import Settings, get_settings
from myntos.core.urls import safe_https_url
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import (
    InvalidSystemUserResourceError,
    SystemUserNotAvailableError,
    SystemUserOrgnrMismatchError,
    SystemUserRemoteError,
    SystemUserRequestNotFoundError,
)
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.altinn import systemregister, systemuser
from myntos.integrations.brreg import BrregError

router = APIRouter(tags=["altinn"])
logger = logging.getLogger(__name__)

# Altinn returns HTTP 400 AUTH-00001 when a requested right is missing from the
# vendor's live Systemregister entry (or not delegable in Altinn).
_AUTH_RIGHT_MISSING_CODE = "AUTH-00001"

# Resources requested by default when a company connects Myntos in Altinn:
# narrow to what Myntos actually calls through systembruker today (RF-1086,
# RR-0002, Frister, Krav og betalinger, skattemelding/Dialogporten, A-melding,
# A07 reconciliation, and Skattekort) so a customer approves the active set
# once rather than re-approving per feature.
DEFAULT_RESOURCES: tuple[str, ...] = (
    systemregister.AKSJONAERREGISTER_RESOURCE,
    systemregister.AARSREGNSKAP_RESOURCE,
    systemregister.FRISTER_RESOURCE,
    systemregister.KRAV_OG_BETALINGER_RESOURCE,
    systemregister.SKATTEMELDING_RESOURCE,
    systemregister.AMELDING_RESOURCE,
    systemregister.AMELDING_AVSTEMMING_RESOURCE,
    systemregister.SKATTEKORT_RESOURCE,
)

# Human-readable bokmål labels for the declared resources, shown on the page.
RESOURCE_LABELS: dict[str, str] = {
    systemregister.AKSJONAERREGISTER_RESOURCE: "Aksjonærregisteroppgaven (RF-1086)",
    systemregister.AARSREGNSKAP_RESOURCE: "Årsregnskap til Regnskapsregisteret (RR-0002)",
    systemregister.SKATTEMELDING_RESOURCE: "Skattemelding og næringsspesifikasjon",
    systemregister.FRISTER_RESOURCE: "Frister hos Skatteetaten",
    systemregister.KRAV_OG_BETALINGER_RESOURCE: "Krav og betalinger hos Skatteetaten",
    systemregister.AMELDING_RESOURCE: "A-melding",
    systemregister.AMELDING_AVSTEMMING_RESOURCE: "A-melding avstemmingsinformasjon (A07)",
    systemregister.SKATTEKORT_RESOURCE: "Skattekort til arbeidsgiver",
    systemregister.RF1321_RESOURCE: "Betalinger til selvstendig næringsdrivende (RF-1321)",
    systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE: (
        "Deklarasjonsoversikt fra Tolletaten (TVINN)"
    ),
    systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE: "Inntektsmelding for sykepenger (NAV)",
    systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE: "Sykmelding til arbeidsgiver (NAV)",
    systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE: (
        "Inntektsmelding for foreldrepenger og svangerskapspenger (NAV)"
    ),
    systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE: (
        "Inntektsmelding for pleie-, opplærings- og omsorgspenger (NAV)"
    ),
}


def is_systemuser_available(settings: Settings | None = None) -> bool:
    """Whether this deployment has Maskinporten and Altinn vendor config for systembruker."""
    settings = settings or get_settings()
    has_mp_key = (
        settings.maskinporten_key_material is not None or settings.maskinporten_key_file is not None
    )
    return bool(
        (settings.maskinporten_client_id or "").strip()
        and has_mp_key
        and settings.altinn_vendor_orgnr.strip()
        and settings.altinn_system_name.strip()
        and settings.altinn_system_redirect_url.strip().startswith("https://")
    )


class SystemUserItemResponse(BaseModel):
    id: int
    system_id: str
    status: str
    approved: bool
    resources: list[str]
    access_packages: list[str]
    confirm_url: str | None
    requested_at: datetime
    checked_at: datetime | None
    approved_at: datetime | None


class SystemUserStatusResponse(BaseModel):
    company_id: int
    available: bool
    approved: bool
    company_verified: bool
    system_id: str | None
    system_user: SystemUserItemResponse | None
    default_resources: list[str]
    resource_labels: dict[str, str]


class CreateSystemUserBody(BaseModel):
    # Optional subset of systemregister.SYSTEM_RESOURCES; defaults to DEFAULT_RESOURCES.
    resources: list[str] | None = Field(default=None, min_length=1, max_length=24)
    # True once the person has acknowledged that another Myntos account already
    # confirmed this orgnr and wants to create a system user here anyway.
    even_if_claimed: bool = False


class RefreshSystemUserBody(BaseModel):
    # True once the person has acknowledged that another Myntos account already
    # confirmed this orgnr before polling approval that will also verify these books.
    even_if_claimed: bool = False


def _to_item(row: CompanySystemUser) -> SystemUserItemResponse:
    return SystemUserItemResponse(
        id=row.id,
        system_id=row.system_id,
        status=row.status,
        approved=row.is_approved,
        resources=list(row.resources),
        access_packages=list(row.access_packages),
        confirm_url=safe_https_url(row.confirm_url),
        requested_at=row.requested_at,
        checked_at=row.checked_at,
        approved_at=row.approved_at,
    )


async def _try_sync_system_rights(
    *,
    requested_resources: tuple[str, ...],
    settings: Settings,
) -> bool:
    """Add any missing ``SYSTEM_RESOURCES`` to Altinn's live system registration."""
    try:
        reg_token = await get_token_provider().get_access_token([systemregister.SCOPE])
        return await systemregister.sync_missing_rights(
            reg_token,
            required_resources=requested_resources,
            settings=settings,
        )
    except (MaskinportenError, systemregister.SystemRegisterError):
        logger.warning(
            "Altinn systemregister auto-sync skipped after %s",
            _AUTH_RIGHT_MISSING_CODE,
        )
        return False


def _status_response(
    company_id: int,
    row: CompanySystemUser | None,
    settings: Settings,
    *,
    has_orgnr: bool = True,
    company_verified: bool = False,
) -> SystemUserStatusResponse:
    available = has_orgnr and is_systemuser_available(settings)
    sys_id: str | None = None
    if available:
        try:
            sys_id = systemregister.system_id(settings)
        except systemregister.NotConfiguredError:
            available = False
    return SystemUserStatusResponse(
        company_id=company_id,
        available=available,
        approved=row.is_approved if row is not None else False,
        company_verified=company_verified,
        system_id=sys_id,
        system_user=_to_item(row) if row is not None else None,
        default_resources=list(DEFAULT_RESOURCES),
        resource_labels=dict(RESOURCE_LABELS),
    )


@router.get(
    "/companies/{company_id}/altinn/systembruker",
    openapi_extra=KEY_READ,
)
async def get_system_user_status(
    context: CurrentCompany,
    db: DbSession,
) -> SystemUserStatusResponse:
    """Read the company's Altinn 3 systembruker connection status.

    Returns whether this deployment supports Altinn 3 systembruker
    (``available``), whether the company has an approved system user
    (``approved``), whether the company's ownership is verified
    (``company_verified``), the default resources requested on creation
    (``default_resources``), and the pending confirmation URL if a request is
    waiting for approval in Altinn.

    In Norwegian accounting, a systembruker (Altinn 3 system user) authorizes
    Myntos to communicate with Skatteetaten APIs such as
    Aksjonærregisteroppgaven (RF-1086) on the company's behalf. Read-only; does
    not contact Altinn. If ``approved`` is false, ask a company administrator
    to create and approve the system user under Innstillinger for selskapet or
    on the Aksjonærregisteroppgave page.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await systemuser_service.latest_for_company(db, context.company)
    return _status_response(
        context.company.id,
        row,
        get_settings(),
        has_orgnr=context.company.has_orgnr and not getattr(context.company, "is_test", False),
        company_verified=context.company.is_verified,
    )


@router.post(
    "/companies/{company_id}/altinn/systembruker",
    status_code=status.HTTP_201_CREATED,
)
async def create_system_user_request(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    body: CreateSystemUserBody | None = None,
) -> SystemUserStatusResponse:
    """Create an Altinn 3 systembruker approval request for the company.

    Contacts Altinn's system-user vendor API with a Maskinporten token and
    returns a ``confirm_url`` where a representative with access-management
    rights in Altinn approves Myntos for the requested resources (defaulting to
    ``DEFAULT_RESOURCES``, or an explicit subset in ``resources``).

    Unverified companies may create a system-user request directly without a
    prior ID-porten login; once Altinn records the approval, polling
    ``/oppdater`` verifies the company's ownership automatically. While
    unverified, another account's existing verified claim on the same orgnr is
    refused with 409 ``company_already_claimed`` unless ``even_if_claimed`` is
    true.

    Requires ``organization:manage`` (owner or admin). Refuses with 503
    ``system_user_not_available`` when Maskinporten or Altinn vendor settings
    are not configured, 429 ``system_user_rate_limited`` when hourly request
    caps are exceeded, 409 ``company_already_claimed`` on an unacknowledged
    duplicate claim, 422 ``invalid_system_user_resource`` if an unknown
    resource is requested, and 502 ``system_user_remote`` if Altinn or
    Maskinporten rejects the request. Closed to API keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Altinn 3 systembruker")
    orgnr = require_company_orgnr(context.company, feature="Altinn 3 systembruker")
    settings = get_settings()
    if not is_systemuser_available(settings):
        raise SystemUserNotAvailableError(
            "Altinn-systembruker er ikke satt opp i denne installasjonen"
        )
    check_system_user_rate_limit(user_id=user.id, company_id=context.company.id)
    if not context.company.is_verified:
        await ledger_service.assert_orgnr_unclaimed_or_acknowledged(
            db,
            company=context.company,
            even_if_claimed=bool(body and body.even_if_claimed),
        )

    allowed = set(systemregister.SYSTEM_RESOURCES)
    requested_resources = tuple(body.resources) if body and body.resources else DEFAULT_RESOURCES
    unknown = [res for res in requested_resources if res not in allowed]
    if unknown:
        raise InvalidSystemUserResourceError(
            "ukjent Altinn-ressurs i forespørselen om systembruker"
        )

    external_ref = systemuser_service.new_external_ref(context.company)
    try:
        token = await get_token_provider().get_access_token([systemuser.SCOPE_WRITE])
        try:
            created = await systemuser.request_system_user(
                token,
                customer_orgnr=orgnr,
                external_ref=external_ref,
                resources=requested_resources,
                settings=settings,
                suppress_error_codes=frozenset({_AUTH_RIGHT_MISSING_CODE}),
            )
        except systemuser.SystemUserError as first_err:
            if (
                first_err.status_code == 400
                and first_err.error_code == _AUTH_RIGHT_MISSING_CODE
                and await _try_sync_system_rights(
                    requested_resources=requested_resources,
                    settings=settings,
                )
            ):
                created = await systemuser.request_system_user(
                    token,
                    customer_orgnr=orgnr,
                    external_ref=external_ref,
                    resources=requested_resources,
                    settings=settings,
                )
            else:
                raise
    except (
        MaskinportenError,
        systemuser.SystemUserError,
        systemregister.NotConfiguredError,
    ) as err:
        logger.exception("Altinn system-user request failed for company %s", context.company.id)
        raise SystemUserRemoteError(
            "Altinn avslo forespørselen om systembruker. Kontroller organisasjonsnummeret og "
            "prøv igjen."
        ) from err

    row = await systemuser_service.record_request(
        db,
        company=context.company,
        system_id=created.system_id or systemregister.system_id(settings),
        external_ref=created.external_ref or external_ref,
        altinn_request_id=created.id,
        status=created.status,
        resources=requested_resources,
        access_packages=(),
        confirm_url=created.confirm_url,
        requested_by_user_id=user.id,
    )
    return _status_response(
        context.company.id,
        row,
        settings,
        company_verified=context.company.is_verified,
    )


@router.post("/companies/{company_id}/altinn/systembruker/oppdater")
async def refresh_system_user_status(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    body: RefreshSystemUserBody | None = None,
) -> SystemUserStatusResponse:
    """Poll Altinn for the current approval status of the company's systembruker request.

    Call this after the company's representative has approved the request on
    Altinn's ``confirm_url`` page. Verifies that Altinn's ``partyOrgNo`` matches
    the company's current ``orgnr`` (refusing with 409
    ``system_user_orgnr_mismatch`` if the number changed after the request was
    created). When Altinn reports ``Accepted`` and the company is not yet
    verified, confirms company ownership automatically (subject to 409
    ``company_already_claimed`` unless ``even_if_claimed`` is true) and
    performs a best-effort Enhetsregisteret refresh before recording the
    approved status.

    Requires ``organization:manage`` (owner or admin). Refuses with 404
    ``system_user_request_not_found`` if no request has been created yet, 409
    ``system_user_orgnr_mismatch`` if Altinn's orgnr disagrees, 409
    ``company_already_claimed`` if another account claimed the orgnr in the
    meantime, 503 ``system_user_not_available`` if unconfigured, and 502
    ``system_user_remote`` if Altinn or Maskinporten cannot be reached. Closed
    to API keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Altinn 3 systembruker")
    orgnr = require_company_orgnr(context.company, feature="Altinn 3 systembruker")
    settings = get_settings()
    if not is_systemuser_available(settings):
        raise SystemUserNotAvailableError(
            "Altinn-systembruker er ikke satt opp i denne installasjonen"
        )

    row = await systemuser_service.latest_for_company(db, context.company)
    if row is None:
        raise SystemUserRequestNotFoundError(
            "det finnes ingen forespørsel om systembruker i Altinn for dette selskapet ennå"
        )

    try:
        token = await get_token_provider().get_access_token([systemuser.SCOPE_READ])
        remote = await systemuser.get_request(token, row.altinn_request_id, settings=settings)
    except (MaskinportenError, systemuser.SystemUserError) as err:
        logger.exception(
            "Altinn system-user status refresh failed for company %s", context.company.id
        )
        raise SystemUserRemoteError(
            "klarte ikke å hente status for systembruker fra Altinn"
        ) from err

    remote_orgnr = remote.customer_orgnr.strip()
    if remote_orgnr and remote_orgnr != orgnr:
        raise SystemUserOrgnrMismatchError(
            "Forespørselen om systembruker i Altinn gjelder et annet organisasjonsnummer "
            "enn selskapet har nå. Opprett en ny forespørsel."
        )

    if remote.is_approved and not context.company.is_verified:
        await ledger_service.confirm_company_via_system_user(
            db,
            company=context.company,
            user_id=user.id,
            confirmed_orgnr=remote_orgnr or orgnr,
            even_if_claimed=bool(body and body.even_if_claimed),
        )
        # Best effort: mirror ``POST /companies/{id}/bekreft`` so a company
        # confirmed via systembruker also gets fresh address/register metadata
        # without ever failing approval if Brønnøysund is slow or unreachable.
        with contextlib.suppress(BrregError):
            await refresh_company_register(db, context.company, context.membership)

    await systemuser_service.update_status(
        db, row, status=remote.status, confirm_url=remote.confirm_url
    )
    return _status_response(
        context.company.id,
        row,
        settings,
        company_verified=context.company.is_verified,
    )
