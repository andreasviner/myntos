"""Shared serializers, config helpers, and test-patchable seams for aksjonaer."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any

from fastapi import Path, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from myntos.aksjonaer import compute, register_prefill
from myntos.aksjonaer._bounds import MAX_DB_INT32
from myntos.aksjonaer.codes import (
    EMISJON_SUBTYPES,
    FISJON_AVGANG_SUBTYPES,
    FISJON_TILGANG_SUBTYPES,
    FONDSEMISJON_SUBTYPES,
    FUSJON_AVGANG_SUBTYPES,
    FUSJON_TILGANG_SUBTYPES,
    KAPITALFORHOYELSE_PALYDENDE_SUBTYPES,
    KAPITALNEDSETTELSE_SUBTYPES,
    KLASSEENDRING_SUBTYPES,
    LIKVIDASJON_SUBTYPES,
    OVERDRAGELSE_SUBTYPES,
    SHARE_CLASS_CODES,
    TILBAKEBETALING_KAPITAL_SUBTYPES,
    UTBYTTE_SUBTYPES,
    UTFISJONERING_SUBTYPES,
    mask_national_id,
)
from myntos.aksjonaer.models import (
    AksjonaerFiling,
    AksjonaerFilingStatus,
    ShareClass,
    ShareEvent,
    Shareholder,
)
from myntos.api.deps import DbSession
from myntos.api.v1.account_profile import lock_live_user_and_session
from myntos.api.v1.systembruker import is_systemuser_available
from myntos.auth.company_2fa import assert_company_2fa_satisfied
from myntos.auth.maskinporten.client import get_token_provider
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import as_utc, utc_now
from myntos.core.clock import oslo_today as _today
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.arsoppgjor.findings import Finding
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AgentAccessDisabledError,
    AgentKeyStoppedError,
)
from myntos.domain.identity.models import AgentKey, CompanyMembership, User, UserSession
from myntos.domain.identity.register_match import name_key, short_key
from myntos.domain.ledger.errors import CompanyNotFoundError, CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company

from .schemas import (
    AksjonaerCodesResponse,
    AksjonaerFilingDocumentResponse,
    AksjonaerFilingResponse,
    ClassSnapshotResponse,
    FindingResponse,
    RegisterPrefillResponse,
    RegisterRoleCandidateResponse,
    ShareClassResponse,
    ShareEventLineResponse,
    ShareEventResponse,
    ShareholderResponse,
)

logger = logging.getLogger("myntos.api.v1.aksjonaer")

_YearQuery = Annotated[int | None, Query(ge=2000, le=2100)]
_PgIdPath = Annotated[int, Path(ge=1, le=MAX_DB_INT32)]


async def lock_company_for_aksjonaer_write(
    db: DbSession,
    *,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
    feature: str,
    expected_orgnr: str | None = None,
    orgnr_changed_detail: str = (
        "organisasjonsnummeret ble endret mens oppslaget mot Enhetsregisteret pågikk. Prøv igjen."
    ),
) -> tuple[Company, CompanyMembership, User]:
    """Lock ``User -> Company FOR UPDATE`` and re-verify live auth, 2FA, membership & orgnr.

    Called after ``release_db_before_io`` on external Brreg / Maskinporten /
    Skatteetaten routes so a user who was deactivated, logged out, removed or
    demoted from ``ledger:write``, blocked by mandatory 2FA, had their agent key
    or company API access revoked, or whose company was closed / changed orgnr
    while external HTTP I/O was in flight cannot mutate the shareholder register
    or transmit RF-1086 filings.
    """
    fresh_session: UserSession | None = None
    if agent_key_id is None and session_id is not None:
        fresh_user, fresh_session = await lock_live_user_and_session(
            db, user_id=user_id, session_id=session_id
        )
    else:
        locked_user = await db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
            if agent_key_id is not None:
                raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
            raise AccountDisabledError("kontoen er deaktivert")
        fresh_user = locked_user

    fresh_company = await db.scalar(
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")

    fresh_membership = await db.scalar(
        select(CompanyMembership)
        .where(
            CompanyMembership.id == membership_id,
            CompanyMembership.company_id == fresh_company.id,
            CompanyMembership.user_id == fresh_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if fresh_membership is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    require_permission(fresh_membership.role, Permission.LEDGER_WRITE)

    # Refresh any cached CompanySecurityPolicy before evaluating mandatory 2FA
    # so enabling 2FA mid-I/O cannot be masked by the pre-I/O identity map.
    await db.scalar(
        select(CompanySecurityPolicy)
        .where(CompanySecurityPolicy.company_id == fresh_company.id)
        .execution_options(populate_existing=True)
    )
    await assert_company_2fa_satisfied(db, fresh_company, fresh_user, session=fresh_session)

    if agent_key_id is not None:
        if not fresh_company.agent_access_enabled:
            raise AgentAccessDisabledError(
                "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
                "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
            )
        if not has_permission(fresh_membership.role, Permission.AGENT_KEY_CREATE):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")
        fresh_key = await db.scalar(
            select(AgentKey)
            .where(
                AgentKey.id == agent_key_id,
                AgentKey.company_id == fresh_company.id,
                AgentKey.user_id == fresh_user.id,
                AgentKey.revoked_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        if fresh_key is None or (
            fresh_key.expires_at is not None and as_utc(fresh_key.expires_at) <= utc_now()
        ):
            raise AgentKeyStoppedError("nøkkelen er stoppet, så det den ba om kan ikke kjøres")

    require_non_test_company(fresh_company, feature=feature)
    if expected_orgnr is not None and fresh_company.orgnr != expected_orgnr:
        raise CompanyOrgnrLockedError(orgnr_changed_detail)
    return fresh_company, fresh_membership, fresh_user


async def refresh_company_system_users(db: DbSession, company_id: int) -> None:
    """Refresh cached ``CompanySystemUser`` rows after ``release_db_before_io``."""
    await db.scalars(
        select(CompanySystemUser)
        .where(CompanySystemUser.company_id == company_id)
        .execution_options(populate_existing=True)
    )


def _default_year(today: date) -> int:
    """In Jan-Jun file last year (due 31 Jan); in Jul-Dec prepare the current year."""
    return today.year - 1 if today.month <= 6 else today.year


def is_submission_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten systembruker and Skatteetaten RF-1086 API are configured."""
    cfg = settings or get_settings()
    return is_systemuser_available(cfg) and bool((cfg.skatteetaten_api_base_url or "").strip())


def _call_today() -> date:
    """Dispatch through ``myntos.api.v1.aksjonaer._today`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.aksjonaer")
    fn: Callable[[], date] = getattr(mod, "_today", _today)
    return fn()


def _call_get_token_provider() -> Any:
    """Dispatch through ``myntos.api.v1.aksjonaer.get_token_provider`` for monkeypatches."""
    mod = sys.modules.get("myntos.api.v1.aksjonaer")
    fn: Callable[[], Any] = getattr(mod, "get_token_provider", get_token_provider)
    return fn()


# --- Serialisation helpers --------------------------------------------------------


def _finding(f: Finding) -> FindingResponse:
    from myntos.core.error_messages_en import localize_text

    return FindingResponse(
        severity=f.severity.value,
        code=f.code,
        message=localize_text(f.message),
    )


def _snapshot(snap: compute.ClassSnapshot) -> ClassSnapshotResponse:
    return ClassSnapshotResponse(
        shares=snap.shares,
        par_value=snap.par_value,
        share_capital=snap.share_capital,
        paid_in_capital=snap.paid_in_capital,
        paid_in_premium=snap.paid_in_premium,
    )


def _share_class_response(sc: ShareClass) -> ShareClassResponse:
    return ShareClassResponse(
        id=sc.id,
        company_id=sc.company_id,
        code=sc.code,
        name=sc.name,
        isin=sc.isin,
        opening_year=sc.opening_year,
        opening_shares=sc.opening_shares,
        opening_par_value=sc.opening_par_value,
        opening_share_capital=sc.opening_share_capital,
        opening_paid_in_capital=sc.opening_paid_in_capital,
        opening_paid_in_premium=sc.opening_paid_in_premium,
    )


def _shareholder_response(
    holder: Shareholder, holdings_map: dict[int, dict[int, int]]
) -> ShareholderResponse:
    per_class = holdings_map.get(holder.id, {})
    return ShareholderResponse(
        id=holder.id,
        company_id=holder.company_id,
        kind=holder.kind,
        name=holder.name,
        national_id_masked=mask_national_id(holder.national_id),
        has_national_id=bool(holder.national_id),
        orgnr=holder.orgnr,
        foreign_id=holder.foreign_id,
        address=holder.address,
        postal_code=holder.postal_code,
        city=holder.city,
        country_code=holder.country_code,
        email=holder.email,
        is_own_shares=holder.is_own_shares,
        opening_holdings={str(sc_id): qty for sc_id, qty in per_class.items()},
    )


def _event_response(
    event: ShareEvent,
    *,
    share_class_code: str,
    holder_names: dict[int, str],
) -> ShareEventResponse:
    return ShareEventResponse(
        id=event.id,
        company_id=event.company_id,
        share_class_id=event.share_class_id,
        share_class_code=share_class_code,
        event_type=event.event_type,
        subtype=event.subtype,
        event_date=event.event_date,
        description=event.description,
        total_shares=event.total_shares,
        par_value_after=event.par_value_after,
        total_amount=event.total_amount,
        premium_amount=event.premium_amount,
        amount_per_share=event.amount_per_share,
        details=event.details,
        lines=[
            ShareEventLineResponse(
                id=line.id,
                shareholder_id=line.shareholder_id,
                shareholder_name=holder_names.get(line.shareholder_id, ""),
                role=line.role,
                shares=line.shares,
                amount=line.amount,
                paid_in_premium=line.paid_in_premium,
                withholding_tax=line.withholding_tax,
                withholding_tax_rate=line.withholding_tax_rate,
                withholding_tax_country=line.withholding_tax_country,
                counterparty_national_id_masked=mask_national_id(line.counterparty_national_id),
                counterparty_orgnr=line.counterparty_orgnr,
            )
            for line in event.lines
        ],
    )


def _filing_response(filing: AksjonaerFiling) -> AksjonaerFilingResponse:
    from myntos.core.error_messages_en import localize_text

    return AksjonaerFilingResponse(
        id=filing.id,
        company_id=filing.company_id,
        share_class_id=filing.share_class_id,
        share_class_code=filing.share_class_code,
        year=filing.year,
        status=filing.status,
        underskjema_count=filing.underskjema_count,
        hovedskjema_id=filing.hovedskjema_id,
        leveranse_referanse=filing.leveranse_referanse,
        dialog_id=filing.dialog_id,
        forsendelse_id=filing.forsendelse_id,
        contact_email=filing.contact_email,
        contact_name=filing.contact_name,
        findings=[
            FindingResponse(
                **{
                    **item,
                    "message": localize_text(str(item.get("message", ""))),
                }
            )
            if isinstance(item, dict) and "message" in item
            else FindingResponse(**item)
            for item in filing.findings
        ],
        submitted_at=filing.submitted_at,
        error=localize_text(filing.error) if filing.error else None,
        documents=[
            AksjonaerFilingDocumentResponse(
                document_type=doc.document_type,
                filename=doc.filename,
                content_type=doc.content_type,
                byte_size=doc.byte_size,
                fetched_at=doc.fetched_at,
            )
            for doc in filing.documents
        ],
    )


def _codes_response() -> AksjonaerCodesResponse:
    return AksjonaerCodesResponse(
        share_classes=dict(SHARE_CLASS_CODES),
        utbytte_subtypes=dict(UTBYTTE_SUBTYPES),
        emisjon_subtypes=dict(EMISJON_SUBTYPES),
        overdragelse_subtypes={key: val[2] for key, val in OVERDRAGELSE_SUBTYPES.items()},
        fondsemisjon_subtypes=dict(FONDSEMISJON_SUBTYPES),
        kapitalforhoyelse_palydende_subtypes=dict(KAPITALFORHOYELSE_PALYDENDE_SUBTYPES),
        kapitalnedsettelse_subtypes=dict(KAPITALNEDSETTELSE_SUBTYPES),
        likvidasjon_subtypes=dict(LIKVIDASJON_SUBTYPES),
        fusjon_tilgang_subtypes=dict(FUSJON_TILGANG_SUBTYPES),
        fisjon_tilgang_subtypes=dict(FISJON_TILGANG_SUBTYPES),
        fusjon_avgang_subtypes=dict(FUSJON_AVGANG_SUBTYPES),
        fisjon_avgang_subtypes=dict(FISJON_AVGANG_SUBTYPES),
        utfisjonering_subtypes=dict(UTFISJONERING_SUBTYPES),
        klasseendring_subtypes=dict(KLASSEENDRING_SUBTYPES),
        tilbakebetaling_kapital_subtypes=dict(TILBAKEBETALING_KAPITAL_SUBTYPES),
    )


def _holdings_by_holder(classes: list[ShareClass]) -> dict[int, dict[int, int]]:
    out: dict[int, dict[int, int]] = {}
    for sc in classes:
        for oh in sc.opening_holdings:
            out.setdefault(oh.shareholder_id, {})[sc.id] = int(oh.shares)
    return out


def _register_prefill_response(
    prefill: register_prefill.RegisterPrefill,
) -> RegisterPrefillResponse:
    return RegisterPrefillResponse(
        fetched_at=as_utc(prefill.fetched_at),
        established_on=prefill.established_on,
        registered_in_foretaksregisteret_on=prefill.registered_in_foretaksregisteret_on,
        share_capital=prefill.share_capital,
        currency=prefill.currency,
        shares=prefill.shares,
        par_value=prefill.par_value,
        par_value_exact=prefill.par_value_exact,
        newly_founded_in_year=prefill.newly_founded_in_year,
        role_candidates=[
            RegisterRoleCandidateResponse(
                name=cand.name,
                role_code=cand.role_code,
                role_description=cand.role_description,
                group=cand.group,
                orgnr=cand.orgnr,
                kind=cand.kind,
            )
            for cand in prefill.role_candidates
        ],
    )


def _contact_role_default(
    user_name: str | None,
    prefill: register_prefill.RegisterPrefill | None,
) -> str | None:
    """Suggest the signed-in person's board/management role from Enhetsregisteret.

    Advisory default for the optional RF-1086 contact role field; never grants
    access or enforces permissions (docs/register-access.md).
    """
    if not user_name or not user_name.strip() or prefill is None:
        return None
    person_cands = [cand for cand in prefill.role_candidates if cand.kind == "person"]
    if not person_cands:
        return None
    full = name_key(user_name)
    for cand in person_cands:
        if name_key(cand.name) == full:
            return cand.role_description.split(",", 1)[0].strip()[:40] or None
    short = short_key(user_name)
    for cand in person_cands:
        cand_short = short_key(cand.name)
        if cand_short and (cand_short == full or (short is not None and cand_short == short)):
            return cand.role_description.split(",", 1)[0].strip()[:40] or None
        if short is not None and name_key(cand.name) == short:
            return cand.role_description.split(",", 1)[0].strip()[:40] or None
    return None


def _snapshot_str(unit: dict[str, Any] | None, *keys: str) -> str | None:
    if not isinstance(unit, dict):
        return None
    for key in keys:
        val = unit.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _failed_submission(filing: AksjonaerFiling, detail: str) -> JSONResponse:
    """Return HTTP 502 while letting DbSession commit the ``feilet`` filing row."""
    from myntos.api.errors import localized_error_detail

    filing.status = AksjonaerFilingStatus.FEILET.value
    filing.error = detail[:1000]
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("aksjonaer_remote", detail),
            "code": "aksjonaer_remote",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )


def _uncertain_submission(filing: AksjonaerFiling, detail: str) -> JSONResponse:
    """Return HTTP 502 while keeping ``sendt`` status when Skatteetaten's reply was lost."""
    from myntos.api.errors import localized_error_detail

    filing.status = AksjonaerFilingStatus.SENDT.value
    filing.error = detail[:1000]
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("aksjonaer_remote", detail),
            "code": "aksjonaer_remote",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )
