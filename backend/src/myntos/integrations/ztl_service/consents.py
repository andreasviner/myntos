"""PSD2 bank consents, account discovery, registration, and entry details."""

from __future__ import annotations

import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.db.session import release_db_before_io
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    InvalidOpenBankingRequestError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    OpenBankingProviderCode,
)
from myntos.domain.bank.service import _cut
from myntos.domain.identity.errors import IdentityError
from myntos.domain.ledger.bankkonto import (
    validate_bank_account,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    CompanyNotFoundError,
    InactiveAccountError,
    InvalidBankAccountError,
    TestCompanyForbiddenError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
)
from myntos.integrations import open_banking, ztl
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
    ZtlScaChallenge,
    ZtlSupportedBank,
    default_consent_expiry,
    map_ztl_consent_status,
)

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    PostIoVerify,
    logger,
)
from ._common import (
    _normalise_bban as _normalise_bban,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from ._entry_details import (
    _format_entry_details_payload as _format_entry_details_payload,
)
from ._entry_details import (
    _resolve_truncated_entry_reference as _resolve_truncated_entry_reference,
)
from ._entry_details import (
    fetch_connected_account_entry_details as fetch_connected_account_entry_details,
)
from ._entry_details import (
    get_stored_connected_account_entry_details as get_stored_connected_account_entry_details,
)
from .gating import require_plan_access
from .onboarding import (
    _assert_ztl_orgnr_not_claimed_by_other_company,
    _resolve_company_orgnr,
    get_latest_onboarding,
)

# --- Bank Consent & Account Discovery (Tests #4, #5, #6, #7, #8) ----------------


async def create_ztl_consent(
    db: AsyncSession,
    *,
    company: Company,
    bic: str,
    bank_user_id: str,
    redirect_uri: str,
    psu: PsuContext,
    country_code: str = "NO",
    bank_branch: str | None = None,
    usage: str = "BUSINESS",
    bank_account_id: int | None = None,
    valid_days: int = 180,
    preferred_sca_method: str = "Redirect",
    organization_number_override: str | None = None,
    user_id: int | None = None,
    session_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> tuple[BankConsent, open_banking.ConsentHealth, ZtlScaChallenge | None]:
    """Create a real ZTL V2 bank consent (Test #5) and persist ``BankConsent``."""
    await require_plan_access(db, company=company)
    safe_redirect = open_banking._validate_redirect_uri(redirect_uri)
    if valid_days not in (90, 180):
        raise InvalidOpenBankingRequestError(
            "Gyldighetstid for PSD2-samtykke må være 90 eller 180 dager."
        )
    usage_norm = usage.strip().upper()
    if usage_norm not in {"BUSINESS", "PRIVATE"}:
        raise InvalidOpenBankingRequestError("Samtykketype (usage) må være BUSINESS eller PRIVATE.")
    sca_pref = preferred_sca_method.strip()
    if sca_pref not in {"Redirect", "Qr"}:
        raise InvalidOpenBankingRequestError("SCA-metode må være Redirect eller Qr.")
    cleaned_user_id = re.sub(r"\s+", "", bank_user_id.strip())
    if not cleaned_user_id:
        raise InvalidOpenBankingRequestError(
            "Oppgi bankens bruker-ID (for eksempel nettbank-ID eller test-bruker-ID i sandbox)."
        )

    cc = country_code.strip().upper()
    bic_clean = bic.strip().upper()
    if bic_clean == "DNBANOKK" and usage_norm == "BUSINESS":
        is_sandbox_sentinel = ztl.resolve_environment() == "sandbox" and (
            cleaned_user_id.upper() in {"REJECTED", "EXPIRED"}
        )
        if not is_sandbox_sentinel:
            if not re.fullmatch(r"[A-Za-z]{2}\d{5}", cleaned_user_id):
                raise InvalidOpenBankingRequestError(
                    "DNB Bedrift krever din 7-tegns bruker-ID (2 bokstaver og 5 siffer, "
                    "f.eks. TB12345 eller TX12345), ikke fødselsnummer. Du finner den i "
                    "DNB Nettbank Bedrift under navnet ditt."
                )
            cleaned_user_id = cleaned_user_id.upper()

    await release_db_before_io(db)
    banks = await client.list_supported_banks(cc)
    bank_info: ZtlSupportedBank | None = next((b for b in banks if b.bic == bic_clean), None)
    if bank_info is not None and bank_info.branches and not (bank_branch or "").strip():
        branch_names = ", ".join(f"{b.name} ({b.branch})" for b in bank_info.branches)
        raise InvalidOpenBankingRequestError(
            f"{bank_info.name} krever valg av bankgren (bank_branch): {branch_names}."
        )

    bank_account: CompanyBankAccount | None = None
    if bank_account_id is not None:
        if not (1 <= bank_account_id <= open_banking._PG_INT32_MAX):
            raise BankAccountNotFoundError("finner ikke bankkontoen")
        bank_account = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    # Prefer the organization number from the latest Accepted onboarding if present
    # (critical in sandbox when testing reserved orgnrs like 111111111).
    latest_ob = await get_latest_onboarding(db, company=company)
    effective_override = organization_number_override
    if (
        not effective_override
        and ztl.resolve_environment() == "sandbox"
        and latest_ob is not None
        and latest_ob.organization_number
    ):
        effective_override = latest_ob.organization_number

    orgnr = _resolve_company_orgnr(
        company,
        organization_number_override=effective_override,
        country_code=cc,
    )
    await _assert_ztl_orgnr_not_claimed_by_other_company(
        db, company=company, country_code=cc, orgnr=orgnr
    )
    company_id = company.id

    async def _verify_post_io(lock: bool = True) -> None:
        if post_io_verify is not None:
            await post_io_verify(lock)
        else:
            await open_banking._reverify_consent_post_io(
                db,
                company_id=company_id,
                user_id=user_id,
                session_id=session_id,
                lock=lock,
            )

    await _verify_post_io(False)

    await release_db_before_io(db)
    resp = await client.create_consent(
        user_id=cleaned_user_id,
        bic=bic_clean,
        callback_url=safe_redirect,
        organization_number=orgnr,
        psu=psu,
        preferred_sca_method=sca_pref,
        bank_branch=bank_branch.strip() if bank_branch else None,
        usage=usage_norm,
    )
    await _verify_post_io(True)
    if bank_account_id is not None:
        bank_account = await db.scalar(
            select(CompanyBankAccount)
            .where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company_id,
            )
            .execution_options(populate_existing=True)
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    now = utc_now()
    mapped_status = map_ztl_consent_status(resp.status)
    consent = BankConsent(
        company_id=company_id,
        provider=OpenBankingProviderCode.ZTL.value,
        bank_account_id=bank_account.id if bank_account is not None else None,
        external_consent_id=resp.consent_id[:128],
        bic=bic_clean[:11],
        bank_name=(bank_info.name[:140] if bank_info is not None else bic_clean),
        bank_branch=bank_branch.strip()[:64] if bank_branch else None,
        usage=usage_norm,
        provider_status=resp.status[:32],
        sca_type=resp.sca.sca_type if resp.sca else None,
        last_ztl_request_id=resp.ztl_request_id,
        status=mapped_status,
        consent_url=(resp.sca.url[:1024] if resp.sca and resp.sca.url else None),
        valid_days=valid_days,
        granted_at=now if mapped_status == BankConsentStatus.AKTIV.value else None,
        expires_at=default_consent_expiry(resp.valid_until, valid_days),
        created_by_user_id=user_id,
        created_at=now,
    )
    consent.bank_account = bank_account
    db.add(consent)
    await db.flush()

    if mapped_status == BankConsentStatus.AKTIV.value:
        # Commit the new BankConsent row before refresh_consent_accounts issues
        # list_accounts HTTP so zero uncommitted INSERT/locks stay open across I/O.
        if not db.in_nested_transaction():
            await db.commit()
        await refresh_consent_accounts(
            db,
            company=company,
            consent=consent,
            psu=psu,
            client=client,
            post_io_verify=_verify_post_io,
        )

    return consent, open_banking.evaluate_consent_health(consent), resp.sca


async def _lock_company_consent(
    db: AsyncSession, *, company: Company, consent_id: int
) -> BankConsent:
    consent = await db.scalar(
        select(BankConsent)
        .where(BankConsent.id == consent_id, BankConsent.company_id == company.id)
        .options(
            selectinload(BankConsent.bank_account),
            selectinload(BankConsent.connected_accounts).selectinload(
                BankConnectedAccount.company_bank_account
            ),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if consent is None:
        raise OpenBankingNotFoundError("Fant ikke banksamtykket for dette selskapet.")
    return consent


async def get_company_consent(
    db: AsyncSession, *, company: Company, consent_id: int
) -> BankConsent:
    consent = await db.scalar(
        select(BankConsent)
        .where(BankConsent.id == consent_id, BankConsent.company_id == company.id)
        .options(
            selectinload(BankConsent.bank_account),
            selectinload(BankConsent.connected_accounts).selectinload(
                BankConnectedAccount.company_bank_account
            ),
        )
    )
    if consent is None:
        raise OpenBankingNotFoundError("Fant ikke banksamtykket for dette selskapet.")
    return consent


async def set_consent_auto_sync(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    auto_sync_enabled: bool,
) -> tuple[BankConsent, open_banking.ConsentHealth]:
    """Enable or disable unattended background AIS sync for one company-scoped consent."""
    await require_plan_access(db, company=company)
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    consent.auto_sync_enabled = auto_sync_enabled
    await db.flush()
    return consent, open_banking.evaluate_consent_health(
        consent, has_connected_accounts=bool(consent.connected_accounts)
    )


async def refresh_consent_status(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> tuple[BankConsent, open_banking.ConsentHealth, ZtlScaChallenge | None]:
    """Poll ZTL ``GET /api/v2/consents`` and auto-discover accounts when status hits ``VALID``."""
    await require_plan_access(db, company=company)
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    if (
        consent.provider != OpenBankingProviderCode.ZTL.value
        or not consent.external_consent_id
        or consent.status == BankConsentStatus.TILBAKEKALT.value
    ):
        return (
            consent,
            open_banking.evaluate_consent_health(
                consent, has_connected_accounts=bool(consent.connected_accounts)
            ),
            None,
        )

    ext_consent_id = consent.external_consent_id
    await release_db_before_io(db)
    resp = await client.get_consent(consent_id=ext_consent_id, psu=psu)
    if post_io_verify is not None:
        await post_io_verify(True)
    consent = await _lock_company_consent(db, company=company, consent_id=consent_id)
    if consent.status == BankConsentStatus.TILBAKEKALT.value:
        # Terminal revocation won the race while ZTL HTTP was in flight; never resurrect.
        # Commit the clean read-only lock rather than rolling back so SQLAlchemy does not
        # expire ``consent`` / ``consent.connected_accounts`` before returning.
        await db.commit()
        return (
            consent,
            open_banking.evaluate_consent_health(
                consent, has_connected_accounts=bool(consent.connected_accounts)
            ),
            None,
        )
    now = utc_now()
    prev_status = consent.status
    mapped = map_ztl_consent_status(resp.status)
    consent.provider_status = resp.status[:32]
    consent.status = mapped
    consent.last_ztl_request_id = resp.ztl_request_id or consent.last_ztl_request_id
    if resp.sca is not None:
        consent.sca_type = resp.sca.sca_type
        if resp.sca.url:
            consent.consent_url = resp.sca.url[:1024]
    if resp.valid_until is not None:
        consent.expires_at = default_consent_expiry(resp.valid_until, consent.valid_days)
    if mapped == BankConsentStatus.AKTIV.value and consent.granted_at is None:
        consent.granted_at = now
    if (
        mapped == BankConsentStatus.UTLOPT.value
        and prev_status in ACTIVE_CONSENT_STATUSES
        and consent.granted_at is None
    ):
        # Preserve granted provenance if a legacy active row without ``granted_at``
        # transitions to ``utlopt`` so it stays distinguishable from an abandoned attempt.
        consent.granted_at = consent.created_at
    if mapped == BankConsentStatus.TILBAKEKALT.value and consent.revoked_at is None:
        consent.revoked_at = now
    # Commit consent mutations before external list_accounts HTTP so zero
    # uncommitted BankConsent row locks stay held across ZTL I/O.
    await db.commit()

    if mapped == BankConsentStatus.AKTIV.value:
        try:
            await refresh_consent_accounts(
                db,
                company=company,
                consent=consent,
                psu=psu,
                client=client,
                post_io_verify=post_io_verify,
            )
            consent = await get_company_consent(db, company=company, consent_id=consent_id)
        except (HTTPException, IdentityError, CompanyNotFoundError, TestCompanyForbiddenError):
            raise
        except Exception:
            logger.warning(
                "Could not auto-fetch accounts right after consent %s became VALID", consent_id
            )
            await db.rollback()
            await db.refresh(company)
            consent = await get_company_consent(db, company=company, consent_id=consent_id)

    return (
        consent,
        open_banking.evaluate_consent_health(
            consent, has_connected_accounts=bool(consent.connected_accounts)
        ),
        resp.sca,
    )


async def revoke_company_consent(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    psu: PsuContext,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> tuple[BankConsent, open_banking.ConsentHealth]:
    """Revoke a ZTL consent at the bank and mark it ``tilbakekalt`` locally."""
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    now = utc_now()
    req_id: str | None = None
    if (
        consent.provider == OpenBankingProviderCode.ZTL.value
        and consent.external_consent_id
        and consent.status
        not in {BankConsentStatus.TILBAKEKALT.value, BankConsentStatus.UTLOPT.value}
    ):
        ext_consent_id = consent.external_consent_id
        await release_db_before_io(db)
        req_id = await client.revoke_consent(consent_id=ext_consent_id, psu=psu)
        if post_io_verify is not None:
            await post_io_verify(True)
    consent = await _lock_company_consent(db, company=company, consent_id=consent_id)
    consent.last_ztl_request_id = req_id or consent.last_ztl_request_id
    consent.status = BankConsentStatus.TILBAKEKALT.value
    consent.provider_status = "REVOKED"
    consent.revoked_at = now
    await db.flush()
    return consent, open_banking.evaluate_consent_health(consent)


async def list_connected_accounts(
    db: AsyncSession, *, company: Company
) -> list[BankConnectedAccount]:
    return list(
        await db.scalars(
            select(BankConnectedAccount)
            .where(BankConnectedAccount.company_id == company.id)
            .options(
                selectinload(BankConnectedAccount.consent),
                selectinload(BankConnectedAccount.company_bank_account),
            )
            .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
        )
    )


async def refresh_consent_accounts(
    db: AsyncSession,
    *,
    company: Company,
    consent: BankConsent,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
    post_io_verify: PostIoVerify | None = None,
) -> list[BankConnectedAccount]:
    """Fetch ``GET /api/v2/accounts`` and upsert ``BankConnectedAccount`` rows (Test #8)."""
    await require_plan_access(db, company=company)
    if not consent.external_consent_id:
        raise OpenBankingConsentRequiredError("Samtykket mangler ekstern samtykke-ID.")
    if consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke aktivt (VALID) ennå. Fullfør BankID-godkjenning først."
        )

    consent_id = consent.id
    ext_consent_id = consent.external_consent_id
    await release_db_before_io(db)
    remote_accounts, req_id = await client.list_accounts(consent_id=ext_consent_id, psu=psu)
    if post_io_verify is not None:
        await post_io_verify(True)
    consent = await _lock_company_consent(db, company=company, consent_id=consent_id)
    if consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke aktivt (VALID) ennå. Fullfør BankID-godkjenning først."
        )
    consent.last_ztl_request_id = req_id or consent.last_ztl_request_id

    company_accounts = list(
        await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    )
    by_bban = {acct.account: acct for acct in company_accounts}

    existing_rows = list(
        await db.scalars(
            select(BankConnectedAccount)
            .where(
                BankConnectedAccount.company_id == company.id,
                BankConnectedAccount.consent_id == consent.id,
            )
            .order_by(BankConnectedAccount.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    by_ext_id = {row.external_account_id: row for row in existing_rows}

    now = utc_now()
    stored: list[BankConnectedAccount] = []
    for item in remote_accounts:
        bban_norm = _normalise_bban(item.bban) or _normalise_bban(item.iban)
        matched_ba = by_bban.get(bban_norm) if bban_norm else None
        row = by_ext_id.get(item.account_id)
        if row is None:
            row = BankConnectedAccount(
                company_id=company.id,
                consent_id=consent.id,
                provider=consent.provider,
                external_account_id=item.account_id[:128],
                created_at=now,
            )
            db.add(row)
        row.company_bank_account_id = (
            matched_ba.id if matched_ba is not None else row.company_bank_account_id
        )
        row.name = _cut(item.name, 140)
        row.bic = _cut(item.bic or consent.bic, 11)
        row.bban = _cut(item.bban or bban_norm, 34)
        row.iban = _cut(item.iban, 34)
        row.country = _cut(item.country, 2)
        row.account_type = _cut(item.account_type, 64)
        row.currency = (item.currency or "NOK")[:3].upper()
        row.owner_name = _cut(item.owner_name, 140)
        row.updated_at = now
        row.consent = consent
        row.company_bank_account = matched_ba
        stored.append(row)

    await db.flush()
    return stored


async def get_connected_account(
    db: AsyncSession, *, company: Company, connected_account_id: int
) -> BankConnectedAccount:
    row = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == connected_account_id,
            BankConnectedAccount.company_id == company.id,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke den tilkoblede bankkontoen for dette selskapet.")
    return row


_CREDIT_ACCOUNT_HINTS = (
    "credit",
    "kreditt",
    "overdraft",
    "kassekreditt",
    "driftskreditt",
    "loan",
)


async def register_connected_account_as_company_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    label: str | None = None,
    ledger_account_number: str | None = None,
    is_primary: bool | None = None,
) -> tuple[BankConnectedAccount, CompanyBankAccount, bool]:
    """Register a discovered PSD2 account as a ``CompanyBankAccount`` in one click.

    Idempotent: if the connected account is already linked, or if the company
    already has a ``CompanyBankAccount`` with the same 11-digit Norwegian BBAN,
    returns the existing row with ``created=False``.
    """
    await require_plan_access(db, company=company)
    # Canonical lock order: Company -> BankConnectedAccount -> CompanyBankAccount (ASC)
    # so concurrent double-clicks serialize primary-flag flips and unique BBAN inserts.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    acct = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == connected_account_id,
            BankConnectedAccount.company_id == company.id,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if acct is None:
        raise OpenBankingNotFoundError("Fant ikke den tilkoblede bankkontoen for dette selskapet.")
    if acct.company_bank_account_id is not None:
        linked = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == acct.company_bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if linked is not None:
            return acct, linked, False

    candidate_bban = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
    if not candidate_bban:
        raise InvalidOpenBankingRequestError(
            "Kun norske bankkontoer med gyldig 11-sifret kontonummer kan registreres "
            "automatisk i selskapet."
        )
    try:
        bban = validate_bank_account(candidate_bban)
    except InvalidBankAccountError as error:
        raise InvalidOpenBankingRequestError(
            f"Kontonummeret fra banken ({candidate_bban}) er ikke et gyldig norsk "
            f"11-sifret kontonummer: {error}"
        ) from error

    existing_accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for existing in existing_accounts:
        if existing.account == bban:
            acct.company_bank_account_id = existing.id
            acct.company_bank_account = existing
            acct.updated_at = utc_now()
            await db.flush()
            return acct, existing, False

    norm_ccy = (acct.currency or "NOK").strip().upper()
    if norm_ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
        norm_ccy = "NOK"

    cleaned_gl = ledger_account_number.strip() if ledger_account_number is not None else None
    if cleaned_gl == "":
        cleaned_gl = None

    if cleaned_gl is not None:
        gl_account = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == cleaned_gl,
            )
        )
        if gl_account is None:
            raise AccountNotFoundError(f"finner ikke hovedbokskonto {cleaned_gl} i kontoplanen")
        if not gl_account.is_active:
            raise InactiveAccountError(
                f"hovedbokskonto {cleaned_gl} er deaktivert. Aktiver den i kontoplanen først"
            )
        if gl_account.account_type not in {AccountType.EIENDEL, AccountType.GJELD}:
            raise InvalidBankStatementError(
                f"konto {cleaned_gl} ({gl_account.description}) er ikke en balansekonto for bank "
                "eller driftskreditt. Velg en eiendels- eller gjeldskonto (for eksempel 1920, "
                "1921, 1925 eller 2390)"
            )
        if gl_account.account_number not in {BANK_ACCOUNT, CASH_ACCOUNT}:
            gl_account.is_bank_account = True
        resolved_gl = cleaned_gl
    else:
        candidates = {
            row.account_number: row
            for row in await db.scalars(
                select(Account).where(
                    Account.company_id == company.id,
                    Account.account_number.in_(("1920", "1921", "1925", "2390")),
                    Account.is_active.is_(True),
                    Account.account_type.in_((AccountType.EIENDEL, AccountType.GJELD)),
                )
            )
        }
        hint_text = f"{acct.account_type or ''} {acct.name or ''}".casefold()
        is_credit_hint = any(token in hint_text for token in _CREDIT_ACCOUNT_HINTS)
        has_primary = any(row.is_primary for row in existing_accounts)
        if norm_ccy != "NOK" and "1925" in candidates:
            resolved_gl = "1925"
        elif is_credit_hint and "2390" in candidates:
            resolved_gl = "2390"
        elif (has_primary or bool(existing_accounts)) and "1921" in candidates:
            resolved_gl = "1921"
        else:
            resolved_gl = BANK_ACCOUNT
        chosen_gl_row = candidates.get(resolved_gl)
        if chosen_gl_row is not None and resolved_gl not in {BANK_ACCOUNT, CASH_ACCOUNT}:
            chosen_gl_row.is_bank_account = True

    bank_display = (acct.consent.bank_name if acct.consent else None) or acct.bic or "Bankkonto"
    if label is not None and label.strip():
        resolved_label = label.strip()[:64]
    elif acct.name and acct.name.strip():
        resolved_label = acct.name.strip()[:64]
    else:
        resolved_label = f"{bank_display} ({bban[-4:]})"[:64]

    resolved_iban: str | None = None
    if acct.iban:
        try:
            resolved_iban = validate_iban(acct.iban)
        except InvalidBankAccountError:
            resolved_iban = None

    resolved_bic: str | None = None
    raw_bic = acct.bic or (acct.consent.bic if acct.consent else None)
    if raw_bic:
        try:
            resolved_bic = validate_bic(raw_bic)
        except InvalidBankAccountError:
            resolved_bic = None

    wants_primary = (not existing_accounts) if is_primary is None else bool(is_primary)
    created = CompanyBankAccount(
        company_id=company.id,
        account=bban,
        label=resolved_label,
        is_primary=False,
        ledger_account_number=resolved_gl,
        currency=norm_ccy,
        iban=resolved_iban,
        bic=resolved_bic,
    )
    try:
        async with db.begin_nested():
            db.add(created)
            await db.flush()
            if wants_primary:
                for other in existing_accounts:
                    if other.is_primary:
                        other.is_primary = False
                await db.flush()
                created.is_primary = True
                await db.flush()
    except IntegrityError:
        concurrent_existing = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.company_id == company.id,
                CompanyBankAccount.account == bban,
            )
        )
        if concurrent_existing is None:
            raise
        acct.company_bank_account_id = concurrent_existing.id
        acct.company_bank_account = concurrent_existing
        acct.updated_at = utc_now()
        await db.flush()
        return acct, concurrent_existing, False

    acct.company_bank_account_id = created.id
    acct.company_bank_account = created
    acct.updated_at = utc_now()
    await db.flush()
    return acct, created, True
