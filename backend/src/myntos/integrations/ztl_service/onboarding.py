"""ZTL company onboarding, international FX enablement, and subscription lifecycle."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import (
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import (
    BankStatementError,
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
    OpenBankingOnboardingRequiredError,
)
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.integrations import (
    open_banking,
    ztl,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    ZtlClient,
)

from ._common import (
    FINAL_ONBOARDING_STATUSES,
    DeactivateSubscriptionResult,
    PostIoVerify,
    SupportedCompanyTypesInfo,
    logger,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .gating import require_plan_access

# --- Onboarding (Tests #1, #2, #3) ----------------------------------------------


def _resolve_company_orgnr(
    company: Company,
    *,
    organization_number_override: str | None,
    country_code: str,
) -> str:
    env = ztl.resolve_environment()
    if organization_number_override and organization_number_override.strip():
        if env != "sandbox":
            raise InvalidOpenBankingRequestError(
                "Organisasjonsnummer kan ikke overstyres i produksjon."
            )
        cleaned = re.sub(r"\s+", "", organization_number_override.strip())
        if not re.fullmatch(r"\d{8,12}", cleaned):
            raise InvalidOpenBankingRequestError(
                "Test-organisasjonsnummer må bestå av 8 til 12 sifre."
            )
        return cleaned

    if not company.orgnr:
        raise InvalidOpenBankingRequestError(
            "Selskapet mangler organisasjonsnummer. "
            "Registrer organisasjonsnummer under Selskapet først."
        )
    cleaned = re.sub(r"\s+", "", company.orgnr.strip())
    if country_code.upper() == "NO" and env == "production":
        validate_orgnr(cleaned)
    return cleaned


@dataclass(frozen=True)
class OnboardingCapabilities:
    """Resolved AIS-feed vs. full-payment onboarding capabilities for one company.

    Separates read-only account-information activation (``ais_ready``) from
    full ZTL KYC/payment onboarding (``payments_enabled`` and
    ``active_payments_onboarding``) so starting or cancelling a payment
    upgrade never disrupts an active read-only bank feed.
    """

    latest: BankOnboarding | None
    ais_ready: bool
    payments_enabled: bool
    accepted_full_onboarding: BankOnboarding | None
    active_payments_onboarding: BankOnboarding | None


async def get_latest_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    provider: str = OpenBankingProviderCode.ZTL.value,
) -> BankOnboarding | None:
    row: BankOnboarding | None = await db.scalar(
        select(BankOnboarding)
        .where(BankOnboarding.company_id == company.id, BankOnboarding.provider == provider)
        .order_by(BankOnboarding.updated_at.desc(), BankOnboarding.id.desc())
        .limit(1)
    )
    return row


async def get_onboarding_capabilities(
    db: AsyncSession,
    *,
    company: Company,
    provider: str = OpenBankingProviderCode.ZTL.value,
) -> OnboardingCapabilities:
    """Inspect all company onboarding rows to resolve AIS and payment state independently."""
    rows = list(
        await db.scalars(
            select(BankOnboarding)
            .where(BankOnboarding.company_id == company.id, BankOnboarding.provider == provider)
            .order_by(BankOnboarding.updated_at.desc(), BankOnboarding.id.desc())
        )
    )
    latest = rows[0] if rows else None
    accepted_full = next((r for r in rows if r.status == "Accepted" and not r.ais_only), None)
    has_accepted_ais = any(r.status == "Accepted" and r.ais_only for r in rows)
    active_payments = next(
        (r for r in rows if not r.ais_only and r.status not in FINAL_ONBOARDING_STATUSES),
        None,
    )
    return OnboardingCapabilities(
        latest=latest,
        ais_ready=(accepted_full is not None) or has_accepted_ais,
        payments_enabled=accepted_full is not None,
        accepted_full_onboarding=accepted_full,
        active_payments_onboarding=None if accepted_full is not None else active_payments,
    )


async def get_supported_company_types(
    *,
    company: Company,
    country_code: str = "NO",
    client: ZtlClient = ZTL_CLIENT,
) -> SupportedCompanyTypesInfo:
    """List ZTL-supported company legal forms and evaluate whether ``company`` is eligible."""
    cc = country_code.strip().upper()
    if cc not in {"NO", "SE", "DK"}:
        raise InvalidOpenBankingRequestError("Støttede land for ZTL-selskapstyper er NO, SE og DK.")
    company_types = tuple(await client.list_supported_company_types(cc))
    org_form = (company.organisation_form or "").strip().upper() or None
    company_supported: bool | None = None
    if cc == "NO" and org_form and company_types:
        supported_codes = {item.code.strip().upper() for item in company_types}
        company_supported = org_form in supported_codes
    return SupportedCompanyTypesInfo(
        country_code=cc,
        company_types=company_types,
        company_organisation_form=org_form,
        company_supported=company_supported,
    )


async def _assert_ztl_orgnr_not_claimed_by_other_company(
    db: AsyncSession,
    *,
    company: Company,
    country_code: str,
    orgnr: str,
    external_onboarding_id: str | None = None,
) -> None:
    """Refuse cross-tenant ZTL onboarding, consent, or cancel on another company's orgnr.

    Myntos talks to ZTL using one shared partner OAuth2 token, while any
    authenticated user can register an unverified company with a public 9-digit
    orgnr. Without single-tenant orgnr exclusivity across open companies, a
    second tenant could trigger ``COMPANY_ALREADY_EXISTS`` to disclose another
    customer's onboarding signers/signing URLs, hijack webhook delivery, or
    terminate another customer's live ZTL subscription.
    """
    cc = country_code.strip().upper()
    cleaned_orgnr = orgnr.strip()
    clauses: list[Any] = [
        (
            (BankOnboarding.country_code == cc)
            & (BankOnboarding.organization_number == cleaned_orgnr)
            & BankOnboarding.status.notin_(("Cancelled", "Rejected"))
        )
    ]
    if external_onboarding_id:
        clauses.append(BankOnboarding.external_onboarding_id == external_onboarding_id.strip())
    claimed = await db.scalar(
        select(BankOnboarding.id)
        .join(Company, Company.id == BankOnboarding.company_id)
        .where(
            BankOnboarding.company_id != company.id,
            BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
            Company.closed_at.is_(None),
            or_(*clauses),
        )
        .limit(1)
    )
    if claimed is not None:
        raise OpenBankingConflictError(
            "Dette organisasjonsnummeret er allerede koblet til bankintegrasjon i et annet "
            "selskap i Myntos."
        )


async def start_or_resume_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    redirect_url: str | None = None,
    country_code: str = "NO",
    organization_number_override: str | None = None,
    ais_only: bool = False,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankOnboarding:
    """Start a new ZTL company onboarding or resume an existing active one with a fresh URL.

    When ``ais_only=True``, uses ZTL's simplified ``POST /onboarding/registration``
    endpoint for read-only Account Information Services (balances and statement sync
    without outgoing payments). Otherwise uses standard full ``POST /onboarding``
    (AIS + PIS), always requesting a fresh browser-unbound URL (Tests #1 and #2).
    """
    await require_plan_access(db, company=company)
    safe_redirect: str | None = None
    if not ais_only:
        if not redirect_url:
            raise InvalidOpenBankingRequestError(
                "Returadresse (redirect_url) må oppgis for selskapsgodkjenning."
            )
        safe_redirect = open_banking._validate_redirect_uri(redirect_url)
    elif redirect_url:
        safe_redirect = open_banking._validate_redirect_uri(redirect_url)
    cc = country_code.strip().upper()
    if cc not in {"NO", "SE", "DK"}:
        raise InvalidOpenBankingRequestError("Støttede land for bankintegrasjon er NO, SE og DK.")
    orgnr = _resolve_company_orgnr(
        company,
        organization_number_override=organization_number_override,
        country_code=cc,
    )
    await _assert_ztl_orgnr_not_claimed_by_other_company(
        db, company=company, country_code=cc, orgnr=orgnr
    )

    # Best-effort pre-onboarding company-form check for Norwegian companies so unsupported
    # legal forms fail fast with a clear Norwegian explanation instead of a cryptic redirect error.
    org_form = (company.organisation_form or "").strip().upper()
    if cc == "NO" and org_form:
        await release_db_before_io(db)
        try:
            supported_types: tuple[
                ztl.ZtlSupportedCompanyType, ...
            ] = await client.list_supported_company_types("NO")
        except (BankStatementError, httpx.HTTPError):
            logger.warning("Could not fetch ZTL supported company types before onboarding")
            supported_types = ()
        if supported_types:
            supported_codes = {item.code.strip().upper() for item in supported_types}
            if org_form not in supported_codes:
                codes_display = ", ".join(sorted(supported_codes))
                raise InvalidOpenBankingRequestError(
                    f"Selskapsformen «{org_form}» støttes ikke for automatisk bankintegrasjon "
                    f"i Norge. Støttede norske selskapsformer er: {codes_display}."
                )
        if post_io_verify is not None:
            await post_io_verify(False)

    now = utc_now()
    if ais_only:
        accepted_rows = list(
            await db.scalars(
                select(BankOnboarding)
                .where(
                    BankOnboarding.company_id == company.id,
                    BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
                    BankOnboarding.organization_number == orgnr,
                    BankOnboarding.status == "Accepted",
                )
                .order_by(BankOnboarding.id.desc())
            )
        )
        if any(not item.ais_only for item in accepted_rows):
            raise OpenBankingConflictError(
                "Selskapet har allerede full bankintegrasjon (kontoinformasjon og direkte "
                "betalinger). Avslutt bankintegrasjonen først hvis du vil registrere på nytt "
                "med kun kontoinformasjon."
            )
        existing_ais = next((item for item in accepted_rows if item.ais_only), None)
        if existing_ais is not None:
            existing_ais.last_checked_at = now
            existing_ais.updated_at = now
            await db.flush()
            return existing_ais

        # Refuse switching silently when a full ZTL onboarding is already active:
        # ZTL's welcome service retains the company record once POST /onboarding has
        # been called (even after cancellation), so silently cancelling an active
        # draft would risk destroying a user's progress without unblocking AIS-only.
        pending_full = await db.scalar(
            select(BankOnboarding)
            .where(
                BankOnboarding.company_id == company.id,
                BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
                BankOnboarding.organization_number == orgnr,
                BankOnboarding.ais_only.is_(False),
                BankOnboarding.status.notin_(tuple(FINAL_ONBOARDING_STATUSES)),
            )
            .order_by(BankOnboarding.id.desc())
            .limit(1)
        )
        if pending_full is not None:
            pending_status = pending_full.status
            if pending_full.external_onboarding_id:
                pending_id = pending_full.id
                pending_ext_id = pending_full.external_onboarding_id
                await release_db_before_io(db)
                live_st = None
                try:
                    live_st = await client.get_onboarding_status(pending_ext_id)
                except (BankStatementError, httpx.HTTPError):
                    logger.debug(
                        "Could not refresh pending ZTL onboarding before AIS switch for company %s",
                        company.id,
                    )
                if live_st is not None:
                    if post_io_verify is not None:
                        await post_io_verify(True)
                    locked_pending = await db.scalar(
                        select(BankOnboarding)
                        .where(
                            BankOnboarding.id == pending_id,
                            BankOnboarding.company_id == company.id,
                        )
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                    if locked_pending is not None:
                        locked_pending.status = live_st.status
                        locked_pending.signing_status = live_st.signing_status
                        locked_pending.signers_json = [
                            {
                                "name": s.name,
                                "status": s.status,
                                "signing_url": s.signing_url,
                                "signed_time": s.signed_time,
                            }
                            for s in live_st.signers
                        ]
                        locked_pending.last_ztl_request_id = (
                            live_st.ztl_request_id or locked_pending.last_ztl_request_id
                        )
                        locked_pending.last_checked_at = now
                        locked_pending.updated_at = now
                        pending_status = locked_pending.status
                        if pending_status in FINAL_ONBOARDING_STATUSES:
                            if not db.in_nested_transaction():
                                await db.commit()
                            else:
                                await db.flush()
                        else:
                            await db.flush()

            if pending_status == "Accepted":
                raise OpenBankingConflictError(
                    "Selskapet har allerede full bankintegrasjon (kontoinformasjon og direkte "
                    "betalinger). Avslutt bankintegrasjonen først hvis du vil registrere på nytt "
                    "med kun kontoinformasjon."
                )
            if pending_status not in FINAL_ONBOARDING_STATUSES:
                raise OpenBankingConflictError(
                    "Selskapet har allerede en pågående selskapsgodkjenning hos ZTL. "
                    "Fullfør den eller avbryt den først."
                )

        await release_db_before_io(db)
        req_id: str | None = None
        try:
            req_id = await client.register_company_ais_only(
                country_code=cc,
                organization_number=orgnr,
            )
        except InvalidOpenBankingRequestError as bad_req:
            detail = getattr(bad_req, "ztl_detail", None)
            msg_lower = (detail.message if detail is not None else "").lower()
            if "company already exists" in msg_lower or "already exists" in msg_lower:
                raise OpenBankingConflictError(
                    "Dette organisasjonsnummeret finnes allerede i ZTLs onboarding-register "
                    "(for eksempel fra en tidligere påbegynt eller avbrutt selskapsgodkjenning). "
                    "Fullfør selskapsgodkjenningen hos ZTL for å koble til banken, eller kontakt "
                    "kontakt@myntos.no for hjelp."
                ) from bad_req
            raise
        except OpenBankingConflictError as conflict:
            detail = getattr(conflict, "ztl_detail", None)
            if detail is not None and detail.failure_code == "COMPANY_ALREADY_EXISTS":
                if post_io_verify is not None:
                    await post_io_verify(True)
                await _assert_ztl_orgnr_not_claimed_by_other_company(
                    db, company=company, country_code=cc, orgnr=orgnr
                )
                fresh_co = await db.scalar(
                    select(Company)
                    .where(Company.id == company.id, Company.closed_at.is_(None))
                    .execution_options(populate_existing=True)
                )
                if ztl.resolve_environment() == "production" and not (
                    fresh_co is not None and fresh_co.is_verified
                ):
                    raise OpenBankingConflictError(
                        "Dette organisasjonsnummeret finnes allerede hos bankleverandøren. "
                        "Bekreft selskapet med Altinn før du kan koble det til her."
                    ) from conflict
                req_id = detail.ztl_request_id
            else:
                raise
        if post_io_verify is not None:
            await post_io_verify(True)
        await _assert_ztl_orgnr_not_claimed_by_other_company(
            db, company=company, country_code=cc, orgnr=orgnr
        )
        row = BankOnboarding(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            ais_only=True,
            country_code=cc,
            organization_number=orgnr,
            external_onboarding_id=None,
            status="Accepted",
            signing_status=None,
            signers_json=[],
            onboarding_url=None,
            redirect_url=safe_redirect[:1024] if safe_redirect else None,
            last_ztl_request_id=req_id,
            last_checked_at=now,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        await db.flush()
        return row

    if safe_redirect is None:
        raise InvalidOpenBankingRequestError(
            "Returadresse (redirect_url) må oppgis for selskapsgodkjenning."
        )
    existing = await db.scalar(
        select(BankOnboarding)
        .where(
            BankOnboarding.company_id == company.id,
            BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
            BankOnboarding.organization_number == orgnr,
            BankOnboarding.ais_only.is_(False),
            BankOnboarding.status.notin_(tuple(FINAL_ONBOARDING_STATUSES)),
        )
        .order_by(BankOnboarding.id.desc())
        .limit(1)
    )
    existing_id = existing.id if existing is not None else None

    await release_db_before_io(db)
    try:
        init = await client.initiate_onboarding(
            country_code=cc,
            organization_number=orgnr,
            redirect_url=safe_redirect,
        )
    except OpenBankingConflictError as conflict:
        detail = getattr(conflict, "ztl_detail", None)
        if detail is not None and detail.failure_code == "COMPANY_ALREADY_EXISTS":
            ext_id = None
            if isinstance(detail.additional_info, dict) and detail.additional_info.get(
                "onboardingId"
            ):
                ext_id = str(detail.additional_info["onboardingId"]).strip()
            await _assert_ztl_orgnr_not_claimed_by_other_company(
                db,
                company=company,
                country_code=cc,
                orgnr=orgnr,
                external_onboarding_id=ext_id,
            )
            fresh_co = (
                await db.scalar(
                    select(Company)
                    .where(Company.id == company.id, Company.closed_at.is_(None))
                    .execution_options(populate_existing=True)
                )
                if existing_id is None and ztl.resolve_environment() == "production"
                else None
            )
            if (
                existing_id is None
                and ztl.resolve_environment() == "production"
                and not (fresh_co is not None and fresh_co.is_verified)
            ):
                raise OpenBankingConflictError(
                    "Dette organisasjonsnummeret finnes allerede hos bankleverandøren. "
                    "Bekreft selskapet med Altinn før du kan koble det til her."
                ) from conflict
            if post_io_verify is not None:
                await post_io_verify(False)
            # Company is already onboarded at ZTL; fetch authoritative status and record Accepted.
            await release_db_before_io(db)
            remote_status = await client.get_onboarding_status_by_orgnr(
                country_code=cc, organization_number=orgnr
            )
            if post_io_verify is not None:
                await post_io_verify(True)
            await _assert_ztl_orgnr_not_claimed_by_other_company(
                db,
                company=company,
                country_code=cc,
                orgnr=orgnr,
                external_onboarding_id=ext_id,
            )
            locked_existing = (
                await db.scalar(
                    select(BankOnboarding)
                    .where(
                        BankOnboarding.id == existing_id,
                        BankOnboarding.company_id == company.id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if existing_id is not None
                else None
            )
            row = locked_existing or BankOnboarding(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                ais_only=False,
                country_code=cc,
                organization_number=orgnr,
                created_by_user_id=user_id,
                created_at=now,
            )
            row.ais_only = False
            row.external_onboarding_id = ext_id or row.external_onboarding_id
            row.status = remote_status.status or "Accepted"
            row.signing_status = remote_status.signing_status
            row.signers_json = [
                {
                    "name": s.name,
                    "status": s.status,
                    "signing_url": s.signing_url,
                    "signed_time": s.signed_time,
                }
                for s in remote_status.signers
            ]
            row.last_ztl_request_id = remote_status.ztl_request_id or detail.ztl_request_id
            row.last_checked_at = now
            row.updated_at = now
            if locked_existing is None:
                db.add(row)
            await db.flush()
            return row
        raise

    # Fetch live signing status BEFORE writing to DB so zero uncommitted writes
    # or row locks are held across ZTL HTTP.
    live_init_status = None
    try:
        live_init_status = await client.get_onboarding_status(init.onboarding_id)
    except (BankStatementError, httpx.HTTPError):
        logger.warning("Could not refresh ZTL onboarding status immediately after initiation")

    if post_io_verify is not None:
        await post_io_verify(True)
    await _assert_ztl_orgnr_not_claimed_by_other_company(
        db,
        company=company,
        country_code=cc,
        orgnr=orgnr,
        external_onboarding_id=init.onboarding_id,
    )
    locked_existing = (
        await db.scalar(
            select(BankOnboarding)
            .where(
                BankOnboarding.id == existing_id,
                BankOnboarding.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing_id is not None
        else None
    )
    if locked_existing is not None:
        row = locked_existing
        row.ais_only = False
        row.external_onboarding_id = init.onboarding_id[:128]
        row.onboarding_url = init.url[:1024]
        row.redirect_url = safe_redirect[:1024]
        row.last_ztl_request_id = init.ztl_request_id
        row.updated_at = now
    else:
        row = BankOnboarding(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            ais_only=False,
            country_code=cc,
            organization_number=orgnr,
            external_onboarding_id=init.onboarding_id[:128],
            status="Created",
            signers_json=[],
            onboarding_url=init.url[:1024],
            redirect_url=safe_redirect[:1024],
            last_ztl_request_id=init.ztl_request_id,
            last_checked_at=now,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)

    if live_init_status is not None:
        row.status = live_init_status.status
        row.signing_status = live_init_status.signing_status
        row.signers_json = [
            {
                "name": s.name,
                "status": s.status,
                "signing_url": s.signing_url,
                "signed_time": s.signed_time,
            }
            for s in live_init_status.signers
        ]
        row.last_ztl_request_id = live_init_status.ztl_request_id or row.last_ztl_request_id
        row.last_checked_at = utc_now()

    await db.flush()
    return row


async def refresh_onboarding_status(
    db: AsyncSession,
    *,
    company: Company,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankOnboarding | None:
    """Poll ZTL for the latest onboarding and international-payments enablement status."""
    caps = await get_onboarding_capabilities(db, company=company)
    row = caps.active_payments_onboarding or caps.accepted_full_onboarding or caps.latest
    if row is None:
        return None

    row_id = row.id
    row_ais_only = row.ais_only
    row_ext_id = row.external_onboarding_id
    row_cc = row.country_code
    row_orgnr = row.organization_number
    now = utc_now()

    await release_db_before_io(db)
    not_found_ais = False
    st = None
    if row_ais_only and not row_ext_id:
        try:
            st = await client.get_onboarding_status_by_orgnr(
                country_code=row_cc,
                organization_number=row_orgnr,
            )
        except OpenBankingNotFoundError:
            not_found_ais = True
    elif row_ext_id:
        st = await client.get_onboarding_status(row_ext_id)
    else:
        st = await client.get_onboarding_status_by_orgnr(
            country_code=row_cc,
            organization_number=row_orgnr,
        )

    intl_status: str | None = None
    if st is not None and st.status == "Accepted":
        try:
            intl_status, _ = await client.get_international_payments_status(
                country_code=row_cc,
                organization_number=row_orgnr,
            )
        except (BankStatementError, httpx.HTTPError):
            logger.debug(
                "International payments enablement status unavailable for company %s", company.id
            )

    if post_io_verify is not None:
        await post_io_verify(True)
    locked_row = await db.scalar(
        select(BankOnboarding)
        .where(BankOnboarding.id == row_id, BankOnboarding.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_row is None:
        return None
    if locked_row.status in {"Cancelled", "Rejected"}:
        # Terminal local cancellation/rejection won the race while ZTL HTTP was in flight.
        return locked_row
    if not_found_ais or st is None:
        # AIS-only registration has no separate KYC workflow; keep Accepted cleanly.
        locked_row.last_checked_at = now
        locked_row.updated_at = now
        await db.flush()
        return locked_row

    # Never regress an already-Accepted onboarding back to an earlier pending state.
    if locked_row.status != "Accepted" or st.status in FINAL_ONBOARDING_STATUSES:
        locked_row.status = st.status
    locked_row.signing_status = st.signing_status
    locked_row.signers_json = [
        {
            "name": s.name,
            "status": s.status,
            "signing_url": s.signing_url,
            "signed_time": s.signed_time,
        }
        for s in st.signers
    ]
    locked_row.last_ztl_request_id = st.ztl_request_id or locked_row.last_ztl_request_id
    locked_row.last_checked_at = now
    locked_row.updated_at = now
    if intl_status:
        locked_row.international_payments_status = intl_status

    await db.flush()
    return locked_row


async def cancel_company_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankOnboarding:
    """Cancel an active ZTL onboarding and refresh status to ``Rejected`` (Test #3)."""
    await require_plan_access(db, company=company)
    caps = await get_onboarding_capabilities(db, company=company)
    row = caps.active_payments_onboarding or caps.latest
    if row is None or not row.external_onboarding_id:
        raise OpenBankingNotFoundError("Fant ingen aktiv onboarding å avbryte for dette selskapet.")
    if row.status in FINAL_ONBOARDING_STATUSES:
        raise OpenBankingConflictError(
            f"Onboarding har allerede sluttstatus «{row.status}» og kan ikke avbrytes."
        )

    row_id = row.id
    ext_id = row.external_onboarding_id
    await release_db_before_io(db)
    req_id = await client.cancel_onboarding(ext_id)
    now = utc_now()
    st = None
    try:
        st = await client.get_onboarding_status(ext_id)
    except (BankStatementError, httpx.HTTPError):
        logger.warning(
            "Could not refresh ZTL onboarding status after cancel for company %s; marking Rejected",
            company.id,
        )

    if post_io_verify is not None:
        await post_io_verify(True)
    locked_row = await db.scalar(
        select(BankOnboarding)
        .where(BankOnboarding.id == row_id, BankOnboarding.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_row is None:
        raise OpenBankingNotFoundError("Fant ingen aktiv onboarding å avbryte for dette selskapet.")
    locked_row.last_ztl_request_id = req_id or locked_row.last_ztl_request_id
    if st is not None:
        locked_row.status = st.status
        locked_row.signing_status = st.signing_status
        locked_row.last_ztl_request_id = st.ztl_request_id or locked_row.last_ztl_request_id
    else:
        locked_row.status = "Rejected"
    locked_row.last_checked_at = now
    locked_row.updated_at = now
    await db.flush()
    return locked_row


async def start_international_payments_enablement(
    db: AsyncSession,
    *,
    company: Company,
    redirect_url: str,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> BankOnboarding:
    """Initiate ZTL's international-payments KYC flow for an already-onboarded company."""
    await require_plan_access(db, company=company)
    safe_redirect = open_banking._validate_redirect_uri(redirect_url)
    caps = await get_onboarding_capabilities(db, company=company)
    row = caps.accepted_full_onboarding
    if row is None:
        if caps.ais_ready:
            raise OpenBankingOnboardingRequiredError(
                "Selskapet er registrert med kun kontoinformasjon (AIS). "
                "Oppgrader til full bankintegrasjon før utenlandsbetalinger kan aktiveres."
            )
        raise OpenBankingOnboardingRequiredError(
            "Selskapet må først ha fullført selskapsgodkjenning "
            "før utenlandsbetalinger kan aktiveres."
        )
    row_id = row.id
    row_cc = row.country_code
    row_orgnr = row.organization_number
    await _assert_ztl_orgnr_not_claimed_by_other_company(
        db,
        company=company,
        country_code=row_cc,
        orgnr=row_orgnr,
        external_onboarding_id=row.external_onboarding_id,
    )
    await release_db_before_io(db)
    url, req_id = await client.enable_international_payments(
        country_code=row_cc,
        organization_number=row_orgnr,
        redirect_url=safe_redirect,
    )
    if post_io_verify is not None:
        await post_io_verify(True)
    locked_row = await db.scalar(
        select(BankOnboarding)
        .where(BankOnboarding.id == row_id, BankOnboarding.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_row is None:
        raise OpenBankingNotFoundError("Fant ingen aktiv onboarding for dette selskapet.")
    locked_row.international_payments_url = (
        url[:1024] if url else locked_row.international_payments_url
    )
    locked_row.international_payments_status = "Pending"
    locked_row.last_ztl_request_id = req_id or locked_row.last_ztl_request_id
    locked_row.updated_at = utc_now()
    await db.flush()
    return locked_row


async def deactivate_company_subscription(
    db: AsyncSession,
    *,
    company: Company,
    country_code: str = "NO",
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> DeactivateSubscriptionResult:
    """Cancel the company's ZTL subscription to stop per-company billing and revoke local consents.

    Tolerates HTTP 404 from ZTL when the company does not have an active remote
    subscription, while still marking local ZTL onboardings ``Cancelled`` and
    active/pending local ZTL consents ``tilbakekalt``.
    """
    onboardings = list(
        await db.scalars(
            select(BankOnboarding)
            .where(
                BankOnboarding.company_id == company.id,
                BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
            )
            .order_by(BankOnboarding.updated_at.desc(), BankOnboarding.id.desc())
        )
    )
    if onboardings:
        cc = onboardings[0].country_code.strip().upper()
        orgnr = onboardings[0].organization_number.strip()
    else:
        cc = country_code.strip().upper()
        if cc not in {"NO", "SE", "DK"}:
            raise InvalidOpenBankingRequestError("Støttede land for ZTL er NO, SE og DK.")
        orgnr = _resolve_company_orgnr(company, organization_number_override=None, country_code=cc)

    remote_cancelled = False
    req_id: str | None = None
    # Never cancel a remote ZTL subscription for an orgnr this company does not
    # actually hold a local ZTL onboarding for, or while another open Myntos
    # company owns an active ZTL onboarding for the same orgnr (prevents
    # cross-tenant DoS via unverified company orgnr).
    if onboardings:
        await _assert_ztl_orgnr_not_claimed_by_other_company(
            db, company=company, country_code=cc, orgnr=orgnr
        )
        await release_db_before_io(db)
        try:
            req_id = await client.cancel_company_subscription(
                country_code=cc, organization_number=orgnr
            )
            remote_cancelled = True
        except OpenBankingNotFoundError:
            remote_cancelled = False

    if post_io_verify is not None:
        await post_io_verify(True)
    now = utc_now()
    locked_onboardings = list(
        await db.scalars(
            select(BankOnboarding)
            .where(
                BankOnboarding.company_id == company.id,
                BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
            )
            .order_by(BankOnboarding.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    onboardings_updated = 0
    for ob in locked_onboardings:
        if ob.status != "Cancelled":
            ob.status = "Cancelled"
            ob.last_ztl_request_id = req_id or ob.last_ztl_request_id
            ob.last_checked_at = now
            ob.updated_at = now
            onboardings_updated += 1

    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(
                BankConsent.company_id == company.id,
                BankConsent.provider == OpenBankingProviderCode.ZTL.value,
                BankConsent.status.in_(
                    (
                        BankConsentStatus.VENTER.value,
                        BankConsentStatus.AKTIV.value,
                        BankConsentStatus.UTLOP_SNART.value,
                    )
                ),
            )
            .order_by(BankConsent.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for consent in consents:
        consent.status = BankConsentStatus.TILBAKEKALT.value
        consent.provider_status = "REVOKED"
        consent.revoked_at = now
        consent.auto_sync_enabled = False

    await db.flush()
    return DeactivateSubscriptionResult(
        country_code=cc,
        organization_number=orgnr,
        remote_cancelled=remote_cancelled,
        onboardings_updated=onboardings_updated,
        consents_revoked=len(consents),
        ztl_request_id=req_id,
    )
