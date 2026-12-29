"""Shared response builders, validation guards, and test-patchable seams for aarsregnskap."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from fastapi.responses import JSONResponse
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm.state import InstanceState

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.compute import (
    BALANCE_LEAF_KEYS,
    BALANCE_LINE_LABELS,
    RESULT_LEAF_KEYS,
    RESULT_LINE_LABELS,
    ComputedAarsregnskap,
    StatementLine,
)
from myntos.aarsregnskap.errors import (
    AarsregnskapChangedError,
    AarsregnskapConfirmationRequiredError,
    AarsregnskapNotReadyError,
    AarsregnskapNotSubmittableError,
    AarsregnskapSubmissionNotAvailableError,
)
from myntos.aarsregnskap.models import (
    AarsregnskapFiling,
    AarsregnskapFilingDocument,
    AarsregnskapFilingStatus,
)
from myntos.api.deps import CurrentCompany, CurrentUser, DbSession
from myntos.api.v1._altinn_inflight import (
    SIGNING_INFLIGHT_CONFLICT_NB,
    is_active_signing_inflight_marker,
    is_signing_inflight_marker,
    make_signing_inflight_marker,
    run_uninterruptible,
)
from myntos.api.v1.skatt import government_login_for, has_usable_login
from myntos.api.v1.systembruker import is_systemuser_available
from myntos.auth.idporten.client import is_configured as idporten_is_configured
from myntos.auth.idporten.vault import is_configured as vault_is_configured
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.core.error_messages_en import localize_text, translate_error_detail
from myntos.core.i18n import current_language
from myntos.core.urls import safe_https_url
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.arsoppgjor.findings import Finding
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.integrations import brreg as brreg_client
from myntos.integrations.aarsregnskap import (
    AarsregnskapClient,
    AarsregnskapClientError,
    InstanceStatusResult,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import (
    AltinnError,
    AltinnToken,
    MachineTokenSource,
    exchange_id_porten_token,
    machine_tokens,
)

from .schemas import (
    AarsregnskapFilingResponse,
    AarsregnskapOverviewResponse,
    AccountMappingAssignmentResponse,
    DraftSettingsResponse,
    FilingDocumentResponse,
    FindingResponse,
    FixedAssetNoteResponse,
    LineOptionResponse,
    ResolvedNotesResponse,
    ShareholderSummaryResponse,
    StatementLineResponse,
)

logger = logging.getLogger("myntos.api.v1.aarsregnskap")


def _today_norway() -> date:
    return oslo_today()


def _default_year() -> int:
    return _call_today_norway().year - 1


def _client_for(app_url: str) -> AarsregnskapClient:
    """Seam for tests to inject a stub Altinn 3 client."""
    return AarsregnskapClient(app_url)


async def _fetch_brreg_regnskap(orgnr: str) -> list[dict[str, Any]]:
    """Seam for tests to stub Brønnøysundregistrene's open Regnskapsregisteret API."""
    return await brreg_client.fetch_regnskap_history(orgnr)


# --- Monkeypatch-aware dispatch helpers -------------------------------------


def _call_today_norway() -> date:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[], date] = getattr(mod, "_today_norway", _today_norway)
    return fn()


def _call_idporten_is_configured() -> bool:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[], bool] = getattr(mod, "idporten_is_configured", idporten_is_configured)
    return fn()


def _call_vault_is_configured() -> bool:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[], bool] = getattr(mod, "vault_is_configured", vault_is_configured)
    return fn()


async def _call_government_login_for(
    db: DbSession,
    user: User,
    *,
    missing: str,
    purpose: Any = None,
) -> tuple[Any, str]:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[..., Awaitable[tuple[Any, str]]] = getattr(
        mod, "government_login_for", government_login_for
    )
    return await fn(db, user, missing=missing, purpose=purpose)


async def _call_exchange_id_porten_token(government_token: str) -> AltinnToken:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[str], Awaitable[AltinnToken]] = getattr(
        mod, "exchange_id_porten_token", exchange_id_porten_token
    )
    return await fn(government_token)


def _call_machine_tokens() -> MachineTokenSource:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[], MachineTokenSource] = getattr(mod, "machine_tokens", machine_tokens)
    return fn()


def _call_client_for(app_url: str) -> AarsregnskapClient:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[str], AarsregnskapClient] = getattr(mod, "_client_for", _client_for)
    return fn(app_url)


async def _call_fetch_brreg_regnskap(orgnr: str) -> list[dict[str, Any]]:
    mod = sys.modules.get("myntos.api.v1.aarsregnskap")
    fn: Callable[[str], Awaitable[list[dict[str, Any]]]] = getattr(
        mod, "_fetch_brreg_regnskap", _fetch_brreg_regnskap
    )
    return await fn(orgnr)


# --- Serializers & guards ---------------------------------------------------


def _line_resp(line: StatementLine) -> StatementLineResponse:
    return StatementLineResponse(
        key=line.key,
        label=line.label,
        kind=line.kind,
        section=line.section,
        orid_current=line.orid_current,
        orid_prior=line.orid_prior,
        current=line.current,
        prior=line.prior,
        note_ref=line.note_ref,
        editable_prior=line.editable_prior,
        accounts=list(line.accounts),
    )


def _finding_dict(finding: Finding) -> dict[str, Any]:
    return {
        "severity": finding.severity.value,
        "code": finding.code,
        "message": finding.message,
    }


def _doc_resp(doc: AarsregnskapFilingDocument) -> FilingDocumentResponse:
    return FilingDocumentResponse(
        id=doc.id,
        document_type=doc.document_type,
        filename=doc.filename,
        content_type=doc.content_type,
        byte_size=doc.byte_size,
        sha256=doc.sha256,
        fetched_at=doc.fetched_at,
    )


def _localize_issue_dicts(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    raw = list(items or [])
    if current_language() != "en":
        return raw
    localized: list[dict[str, Any]] = []
    for item in raw:
        msg = item.get("message")
        if isinstance(msg, str):
            localized.append({**item, "message": localize_text(msg)})
        else:
            localized.append(dict(item))
    return localized


def _filing_resp(
    filing: AarsregnskapFiling, *, current_hash: str | None = None
) -> AarsregnskapFilingResponse:
    return AarsregnskapFilingResponse(
        id=filing.id,
        year=filing.year,
        status=filing.status,
        auth_method=filing.auth_method,
        altinn_instance_id=filing.altinn_instance_id,
        hovedskjema_data_id=filing.hovedskjema_data_id,
        underskjema_data_id=filing.underskjema_data_id,
        altinn_portal_url=safe_https_url(filing.altinn_portal_url),
        content_hash=filing.content_hash,
        stale=current_hash is not None and filing.content_hash != current_hash,
        aarsresultat=filing.aarsresultat,
        sum_eiendeler=filing.sum_eiendeler,
        sum_egenkapital=filing.sum_egenkapital,
        fastsettelsedato=filing.fastsettelsedato,
        bekreftende_representant=filing.bekreftende_representant,
        validation_issues=_localize_issue_dicts(filing.validation_issues),
        findings=_localize_issue_dicts(filing.findings),
        signed_by_name=filing.signed_by_name,
        created_at=filing.created_at,
        locked_at=filing.locked_at,
        signed_at=filing.signed_at,
        receipt_received_at=filing.receipt_received_at,
        error=(
            None
            if is_signing_inflight_marker(filing.error)
            else (localize_text(filing.error) if filing.error else None)
        ),
        documents=[_doc_resp(d) for d in filing.documents],
    )


async def _overview_response(
    db: DbSession,
    context: CurrentCompany,
    user: CurrentUser,
    computed: ComputedAarsregnskap,
) -> AarsregnskapOverviewResponse:
    settings = get_settings()
    app_url = (settings.altinn_aarsregnskap_app_url or "").strip()
    sys_available = is_systemuser_available(settings)
    sys_approved = (
        await systemuser_service.approved_for_resource(
            db, context.company, systemregister.AARSREGNSKAP_RESOURCE
        )
        is not None
    )
    idp_available = _call_idporten_is_configured() and _call_vault_is_configured()
    idp_logged_in = (
        await has_usable_login(db, user, purpose="aarsregnskap") if idp_available else False
    )
    filings = await aarsregnskap_service.list_filings(db, context.company, year=computed.year)

    n = computed.notes
    d = computed.draft
    fa = n.anleggsmidler
    return AarsregnskapOverviewResponse(
        company_id=context.company.id,
        orgnr=context.company.orgnr,
        company_name=context.company.name,
        organisation_form=computed.organisation_form,
        year=computed.year,
        start_date=computed.start_date,
        end_date=computed.end_date,
        year_closed=computed.year_closed,
        has_prior_year_in_books=computed.has_prior_year_in_books,
        uses_prior_year_overrides=computed.uses_prior_year_overrides,
        brreg_last_submitted_year=computed.brreg_last_submitted_year,
        driftsinntekter=computed.driftsinntekter,
        driftsresultat=computed.driftsresultat,
        resultat_for_skatt=computed.resultat_for_skatt,
        skattekostnad=computed.skattekostnad,
        aarsresultat=computed.aarsresultat,
        sum_anleggsmidler=computed.sum_anleggsmidler,
        sum_omlopsmidler=computed.sum_omlopsmidler,
        sum_eiendeler=computed.sum_eiendeler,
        sum_innskutt_egenkapital=computed.sum_innskutt_egenkapital,
        sum_opptjent_egenkapital=computed.sum_opptjent_egenkapital,
        sum_egenkapital=computed.sum_egenkapital,
        sum_langsiktig_gjeld=computed.sum_langsiktig_gjeld,
        sum_kortsiktig_gjeld=computed.sum_kortsiktig_gjeld,
        sum_gjeld=computed.sum_gjeld,
        sum_egenkapital_og_gjeld=computed.sum_egenkapital_og_gjeld,
        balance_diff=computed.balance_diff,
        rounding_adjustment=computed.rounding_adjustment,
        content_hash=computed.content_hash,
        result_lines=[_line_resp(r) for r in computed.result_lines],
        disposition_lines=[_line_resp(r) for r in computed.disposition_lines],
        balance_asset_lines=[_line_resp(r) for r in computed.balance_asset_lines],
        balance_equity_liability_lines=[
            _line_resp(r) for r in computed.balance_equity_liability_lines
        ],
        off_balance_lines=[_line_resp(r) for r in computed.off_balance_lines],
        account_assignments=[
            AccountMappingAssignmentResponse(
                account_number=a.account_number,
                description=a.description,
                statement=a.statement,
                default_key=a.default_key,
                mapped_key=a.mapped_key,
                is_custom=a.is_custom,
                amount=a.amount,
            )
            for a in computed.account_assignments
        ],
        available_result_lines=[
            LineOptionResponse(key=k, label=RESULT_LINE_LABELS[k]) for k in RESULT_LEAF_KEYS
        ],
        available_balance_lines=[
            LineOptionResponse(key=k, label=BALANCE_LINE_LABELS[k]) for k in BALANCE_LEAF_KEYS
        ],
        draft=DraftSettingsResponse(
            small_company=d.small_company,
            is_parent=d.is_parent,
            consolidated=d.consolidated,
            winding_up_accounts=d.winding_up_accounts,
            auditor_elected_out=d.auditor_elected_out,
            prepared_by_external_accountant=d.prepared_by_external_accountant,
            external_accountant_assistance=d.external_accountant_assistance,
            approval_date=d.approval_date,
            confirming_representative=d.confirming_representative,
            contact_email=d.contact_email,
            board_meeting_date=d.board_meeting_date,
            board_place=d.board_place,
            board_members=list(d.board_members),
            general_meeting_date=d.general_meeting_date,
            general_meeting_place=d.general_meeting_place,
            general_meeting_chair=d.general_meeting_chair,
            general_meeting_cosigner=d.general_meeting_cosigner,
            dividend_proposed=d.dividend_proposed,
            prior_year_overrides=dict(d.prior_year_overrides),
            account_mapping=dict(d.account_mapping),
        ),
        notes=ResolvedNotesResponse(
            regnskapsprinsipper=n.regnskapsprinsipper,
            usikkerhet_fortsatt_drift=n.usikkerhet_fortsatt_drift,
            usikkerhet_fortsatt_drift_tekst=n.usikkerhet_fortsatt_drift_tekst,
            antall_aarsverk=n.antall_aarsverk,
            har_otp_plikt=n.har_otp_plikt,
            otp_tekst=n.otp_tekst,
            lonn_aarets=n.lonn_aarets,
            lonn_fjoraarets=n.lonn_fjoraarets,
            arbeidsgiveravgift_aarets=n.arbeidsgiveravgift_aarets,
            arbeidsgiveravgift_fjoraarets=n.arbeidsgiveravgift_fjoraarets,
            pensjon_aarets=n.pensjon_aarets,
            pensjon_fjoraarets=n.pensjon_fjoraarets,
            andre_ytelser_aarets=n.andre_ytelser_aarets,
            andre_ytelser_fjoraarets=n.andre_ytelser_fjoraarets,
            sum_lonnskostnad_aarets=n.sum_lonnskostnad_aarets,
            sum_lonnskostnad_fjoraarets=n.sum_lonnskostnad_fjoraarets,
            lonnskostnad_fritekst=n.lonnskostnad_fritekst,
            aksjekapital_tekst=n.aksjekapital_tekst,
            antall_aksjer=n.antall_aksjer,
            paalydende=n.paalydende,
            aksjonaerer=[
                ShareholderSummaryResponse(
                    name=s.name,
                    shares=s.shares,
                    ownership_percent=s.ownership_percent,
                    share_class=s.share_class,
                )
                for s in n.aksjonaerer
            ],
            egne_aksjer_antall=n.egne_aksjer_antall,
            anleggsmidler=FixedAssetNoteResponse(
                tangible_opening_cost=fa.tangible_opening_cost,
                tangible_additions=fa.tangible_additions,
                tangible_disposals=fa.tangible_disposals,
                tangible_closing_cost=fa.tangible_closing_cost,
                tangible_year_depreciation=fa.tangible_year_depreciation,
                tangible_accumulated_depreciation=fa.tangible_accumulated_depreciation,
                tangible_carrying_value=fa.tangible_carrying_value,
                intangible_opening_cost=fa.intangible_opening_cost,
                intangible_additions=fa.intangible_additions,
                intangible_disposals=fa.intangible_disposals,
                intangible_closing_cost=fa.intangible_closing_cost,
                intangible_year_depreciation=fa.intangible_year_depreciation,
                intangible_accumulated_depreciation=fa.intangible_accumulated_depreciation,
                intangible_carrying_value=fa.intangible_carrying_value,
            ),
            anleggsmidler_fritekst=n.anleggsmidler_fritekst,
            bundne_bankinnskudd=n.bundne_bankinnskudd,
            gjeld_over_fem_aar=n.gjeld_over_fem_aar,
            pantstillelser_gjeld=n.pantstillelser_gjeld,
            pantsatte_eiendeler_verdi=n.pantsatte_eiendeler_verdi,
            garantiforpliktelser=n.garantiforpliktelser,
            gjeld_fritekst=n.gjeld_fritekst,
            laan_til_styret=n.laan_til_styret,
            laan_til_daglig_leder=n.laan_til_daglig_leder,
            sikkerhet_styret=n.sikkerhet_styret,
            sikkerhet_daglig_leder=n.sikkerhet_daglig_leder,
            laan_rentesats_styret=n.laan_rentesats_styret,
            laan_rentesats_daglig_leder=n.laan_rentesats_daglig_leder,
            laan_vilkaar_styret=n.laan_vilkaar_styret,
            laan_vilkaar_daglig_leder=n.laan_vilkaar_daglig_leder,
            laan_fritekst=n.laan_fritekst,
            egenkapital_ib=n.egenkapital_ib,
            egenkapital_aarsresultat=n.egenkapital_aarsresultat,
            egenkapital_utbytte=n.egenkapital_utbytte,
            egenkapital_andre_endringer=n.egenkapital_andre_endringer,
            egenkapital_ub=n.egenkapital_ub,
            skatt_tekst=n.skatt_tekst,
            ytterligere_opplysninger=n.ytterligere_opplysninger,
            egendefinerte_noter=list(n.egendefinerte_noter),
        ),
        findings=[
            FindingResponse(
                severity=f.severity.value,
                code=f.code,
                message=localize_text(f.message),
            )
            for f in computed.findings
        ],
        blocked=computed.blocked,
        submission_available=bool(app_url),
        systembruker_available=sys_available,
        systembruker_approved=sys_approved,
        id_porten_available=idp_available,
        id_porten_logged_in=idp_logged_in,
        filings=[_filing_resp(f, current_hash=computed.content_hash) for f in filings],
    )


def _require_app_url() -> str:
    app_url = (get_settings().altinn_aarsregnskap_app_url or "").strip()
    if not app_url:
        raise AarsregnskapSubmissionNotAvailableError(
            "Innsending av årsregnskap til Altinn er ikke satt opp i denne installasjonen "
            "(ALTINN_AARSREGNSKAP_APP_URL mangler)."
        )
    return app_url


_UNCERTAIN_SIGN_DETAIL = (
    "Svaret fra Altinn gikk tapt under signering. Årsregnskapet kan likevel være signert og "
    "innsendt i Altinn. Oppdater status eller kontroller Altinn før du eventuelt forsøker å "
    "signere på nytt."
)


def _is_uncertain_signing_error(err: BaseException) -> bool:
    """Whether a signing failure leaves Altinn's signature state uncertain (timeout/5xx/drop)."""
    if isinstance(err, (AarsregnskapClientError, AltinnInstanceError)):
        if err.status_code is not None:
            return err.status_code >= 500 or err.status_code < 400
        if err.uncertain:
            return True
        text = str(err).lower()
        if "failed (4" in text:
            return False
        if any(
            marker in text
            for marker in (
                "could not reach",
                "timeout",
                "timed out",
                "connection",
                "502",
                "503",
                "504",
                "500",
                "did not answer with json",
                "unexpected json",
            )
        ):
            return True
    return False


def _require_ready_and_confirmed(
    computed: ComputedAarsregnskap,
    *,
    bekreftet: bool,
    aarsresultat: int,
    sum_eiendeler: int,
) -> None:
    if not bekreftet:
        raise AarsregnskapConfirmationRequiredError(
            "Du må bekrefte at årsregnskapet og notene er kontrollert før innsending."
        )
    if computed.blocked:
        first_err = next((f.message for f in computed.findings if f.severity.value == "feil"), "")
        raise AarsregnskapNotReadyError(
            f"Årsregnskapet har feil som må rettes før innsending: {localize_text(first_err)}"
        )
    if computed.aarsresultat != aarsresultat or computed.sum_eiendeler != sum_eiendeler:
        raise AarsregnskapChangedError(
            "Regnskapet eller utkastet har endret seg siden tallene ble vist. Last siden på "
            "nytt og kontroller tallene før innsending."
        )


async def lock_company_and_aarsregnskap_filing(
    db: DbSession, company: Company, filing_id: int
) -> AarsregnskapFiling:
    """Acquire canonical ``Company -> AarsregnskapFiling FOR UPDATE`` with fresh state."""
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    return await aarsregnskap_service.get_filing(db, company, filing_id, lock=True)


_FILED_AARSREGNSKAP_STATUSES = (
    AarsregnskapFilingStatus.SIGNERT.value,
    AarsregnskapFilingStatus.MOTTATT.value,
)


def _remote_sign_error_response(
    detail_nb: str, *, filing_id: int, altinn_instance_id: str | None
) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={
            "detail": translate_error_detail(
                "aarsregnskap_remote",
                detail_nb,
                language=current_language(),
            ),
            "code": "aarsregnskap_remote",
            "filing_id": filing_id,
            "altinn_instance_id": altinn_instance_id,
        },
    )


async def execute_locked_sign_and_submit(
    db: DbSession,
    *,
    company: Company,
    user: User,
    filing_id: int,
    altinn_instance_id: str,
    ref: InstanceRef,
    client: AarsregnskapClient,
    altinn_token: str,
    expected_content_hash: str | None,
    failure_detail_nb: str,
) -> InstanceStatusResult | JSONResponse:
    """Reserve in-flight signing under canonical lock, call Altinn, and commit ``SIGNERT``.

    Never holds DB locks across Altinn HTTP, runs cancellation-critical commits
    via :func:`run_uninterruptible`, keeps ``KLARGJORT`` when ``confirm`` fails
    before signing starts, and refuses to downgrade ``SIGNERT``/``MOTTATT``.
    """
    # A best-effort archive rollback right before signing expires session-attached
    # ORM instances (including ``user``); reload them before accessing attributes.
    for obj in (company, user):
        state = sa_inspect(obj, raiseerr=False)
        if isinstance(state, InstanceState) and state.expired:
            await db.refresh(obj)
    locked = await lock_company_and_aarsregnskap_filing(db, company, filing_id)
    if locked.status not in (
        AarsregnskapFilingStatus.LAAST.value,
        AarsregnskapFilingStatus.KLARGJORT.value,
    ):
        raise AarsregnskapNotSubmittableError(
            f"Innsendingen har status «{locked.status}» og kan ikke signeres på nytt."
        )
    if not locked.altinn_instance_id:
        raise AarsregnskapNotSubmittableError(
            "Innsendingen mangler Altinn-instans-ID og kan ikke signeres."
        )
    if is_active_signing_inflight_marker(locked.error):
        raise AarsregnskapNotSubmittableError(SIGNING_INFLIGHT_CONFLICT_NB)
    if expected_content_hash is not None and locked.content_hash != expected_content_hash:
        raise AarsregnskapChangedError(
            "Regnskapet eller notene er endret etter at denne innsendingen ble klargjort. "
            "Klargjør en ny innsending med oppdaterte tall før signering."
        )
    needs_confirm_lock = locked.status == AarsregnskapFilingStatus.KLARGJORT.value
    confirm_completed = not needs_confirm_lock
    signing_attempted = False
    signer_user_id = user.id
    signer_full_name = user.full_name
    locked.error = make_signing_inflight_marker()
    await db.commit()

    async def _persist_confirmed_lock() -> str:
        row = await lock_company_and_aarsregnskap_filing(db, company, filing_id)
        if row.status == AarsregnskapFilingStatus.KLARGJORT.value:
            row.status = AarsregnskapFilingStatus.LAAST.value
            row.locked_at = row.locked_at or utc_now()
        status_after = row.status
        if status_after != AarsregnskapFilingStatus.LAAST.value and is_signing_inflight_marker(
            row.error
        ):
            row.error = None
        # Always commit to release Company + AarsregnskapFiling FOR UPDATE locks
        # without expiring caller ORM objects (expire_on_commit=False) or opening
        # a fresh transaction via db.refresh() before sign_and_submit HTTP.
        await db.commit()
        return status_after

    async def _record_error(err: BaseException, *, uncertain: bool, during_sign: bool) -> str:
        await db.rollback()
        await db.refresh(company)
        row = await lock_company_and_aarsregnskap_filing(db, company, filing_id)
        if row.status in _FILED_AARSREGNSKAP_STATUSES:
            if is_signing_inflight_marker(row.error):
                row.error = None
            await db.commit()
            return _UNCERTAIN_SIGN_DETAIL if (uncertain and during_sign) else failure_detail_nb
        if not during_sign:
            if uncertain:
                # Confirm failed or was cancelled before signing ever started:
                # never promote KLARGJORT -> LAAST or write uncertain-sign copy.
                row.error = None if isinstance(err, asyncio.CancelledError) else str(err)[:1000]
            else:
                row.status = AarsregnskapFilingStatus.FEILET.value
                row.error = str(err)[:1000]
            await db.commit()
            return failure_detail_nb
        if uncertain:
            row.status = AarsregnskapFilingStatus.LAAST.value
            row.error = f"{_UNCERTAIN_SIGN_DETAIL} ({str(err) or type(err).__name__})"[:1000]
            await db.commit()
            return _UNCERTAIN_SIGN_DETAIL
        row.status = AarsregnskapFilingStatus.FEILET.value
        row.error = str(err)[:1000]
        await db.commit()
        return failure_detail_nb

    async def _commit_signed() -> None:
        now = utc_now()
        row = await lock_company_and_aarsregnskap_filing(db, company, filing_id)
        if row.status != AarsregnskapFilingStatus.MOTTATT.value:
            row.status = AarsregnskapFilingStatus.SIGNERT.value
        row.signed_by_user_id = row.signed_by_user_id or signer_user_id
        row.signed_by_name = row.signed_by_name or signer_full_name
        row.signed_at = row.signed_at or now
        row.error = None
        await db.commit()

    if needs_confirm_lock:
        try:
            await client._apps.process_next(ref, token=altinn_token, action="confirm")
            confirm_completed = True
        except (AarsregnskapClientError, AltinnInstanceError, AltinnError) as err:
            logger.exception("Årsregnskap confirm lock failed for filing %s", filing_id)
            uncertain = _is_uncertain_signing_error(err)
            detail_nb = await run_uninterruptible(
                _record_error(err, uncertain=uncertain, during_sign=False)
            )
            return _remote_sign_error_response(
                detail_nb, filing_id=filing_id, altinn_instance_id=altinn_instance_id
            )
        except BaseException as err:
            await run_uninterruptible(_record_error(err, uncertain=True, during_sign=False))
            raise
        try:
            status_after = await run_uninterruptible(_persist_confirmed_lock())
        except BaseException as err:
            await run_uninterruptible(_record_error(err, uncertain=True, during_sign=False))
            raise
        if status_after != AarsregnskapFilingStatus.LAAST.value:
            raise AarsregnskapNotSubmittableError(
                f"Innsendingen har status «{status_after}» og kan ikke signeres på nytt."
            )

    assert confirm_completed  # noqa: S101
    try:
        signing_attempted = True
        result = await client.sign_and_submit(ref, id_porten_altinn_token=altinn_token)
    except (AarsregnskapClientError, AltinnInstanceError, AltinnError) as err:
        logger.exception("Årsregnskap signing failed for filing %s", filing_id)
        uncertain = _is_uncertain_signing_error(err)
        detail_nb = await run_uninterruptible(
            _record_error(err, uncertain=uncertain, during_sign=signing_attempted)
        )
        return _remote_sign_error_response(
            detail_nb, filing_id=filing_id, altinn_instance_id=altinn_instance_id
        )
    except BaseException as err:
        await run_uninterruptible(_record_error(err, uncertain=True, during_sign=signing_attempted))
        raise

    await run_uninterruptible(_commit_signed())
    return result
