"""PSD2 bank consents, account discovery, registration, and entry details."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    InvalidOpenBankingRequestError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.models import (
    LEGACY_BANK_REFERENCE_LENGTH,
    MAX_BANK_REFERENCE_LENGTH,
    BankStatement,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    OpenBankingProviderCode,
)
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.bankkonto import (
    validate_bank_account,
    validate_bic,
    validate_iban,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    InactiveAccountError,
    InvalidBankAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
)
from myntos.integrations import (
    open_banking,
    ztl,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlClient,
    ZtlScaChallenge,
    ZtlSupportedBank,
    default_consent_expiry,
    map_ztl_consent_status,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    logger,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .gating import require_plan_access
from .onboarding import (
    _assert_ztl_orgnr_not_claimed_by_other_company,
    _resolve_company_orgnr,
    get_latest_onboarding,
)

# --- Bank Consent & Account Discovery (Tests #4, #5, #6, #7, #8) ----------------


def _normalise_bban(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if cleaned.startswith("NO") and len(cleaned) == 15 and cleaned[4:].isdigit():
        return cleaned[4:]
    if re.fullmatch(r"\d{11}", cleaned):
        return cleaned
    return None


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
    client: ZtlClient = ZTL_CLIENT,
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

    banks = await client.list_supported_banks(cc)
    bank_info: ZtlSupportedBank | None = next((b for b in banks if b.bic == bic_clean), None)
    if bank_info is not None and bank_info.branches and not (bank_branch or "").strip():
        branch_names = ", ".join(f"{b.name} ({b.branch})" for b in bank_info.branches)
        raise InvalidOpenBankingRequestError(
            f"{bank_info.name} krever valg av bankgren (bank_branch): {branch_names}."
        )

    bank_account: CompanyBankAccount | None = None
    if bank_account_id is not None:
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

    now = utc_now()
    mapped_status = map_ztl_consent_status(resp.status)
    consent = BankConsent(
        company_id=company.id,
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
        await refresh_consent_accounts(db, company=company, consent=consent, psu=psu, client=client)

    return consent, open_banking.evaluate_consent_health(consent), resp.sca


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
) -> tuple[BankConsent, open_banking.ConsentHealth, ZtlScaChallenge | None]:
    """Poll ZTL ``GET /api/v2/consents`` and auto-discover accounts when status hits ``VALID``."""
    await require_plan_access(db, company=company)
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    if consent.provider != OpenBankingProviderCode.ZTL.value or not consent.external_consent_id:
        return (
            consent,
            open_banking.evaluate_consent_health(
                consent, has_connected_accounts=bool(consent.connected_accounts)
            ),
            None,
        )

    resp = await client.get_consent(consent_id=consent.external_consent_id, psu=psu)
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
    await db.flush()

    if mapped == BankConsentStatus.AKTIV.value:
        try:
            await refresh_consent_accounts(
                db, company=company, consent=consent, psu=psu, client=client
            )
        except Exception:
            logger.warning(
                "Could not auto-fetch accounts right after consent %s became VALID", consent.id
            )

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
) -> tuple[BankConsent, open_banking.ConsentHealth]:
    """Revoke a ZTL consent at the bank and mark it ``tilbakekalt`` locally."""
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    now = utc_now()
    if (
        consent.provider == OpenBankingProviderCode.ZTL.value
        and consent.external_consent_id
        and consent.status
        not in {BankConsentStatus.TILBAKEKALT.value, BankConsentStatus.UTLOPT.value}
    ):
        req_id = await client.revoke_consent(consent_id=consent.external_consent_id, psu=psu)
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
) -> list[BankConnectedAccount]:
    """Fetch ``GET /api/v2/accounts`` and upsert ``BankConnectedAccount`` rows (Test #8)."""
    await require_plan_access(db, company=company)
    if not consent.external_consent_id:
        raise OpenBankingConsentRequiredError("Samtykket mangler ekstern samtykke-ID.")
    if consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke aktivt (VALID) ennå. Fullfør BankID-godkjenning først."
        )

    remote_accounts, req_id = await client.list_accounts(
        consent_id=consent.external_consent_id, psu=psu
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
            select(BankConnectedAccount).where(
                BankConnectedAccount.company_id == company.id,
                BankConnectedAccount.consent_id == consent.id,
            )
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
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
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
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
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
    db.add(created)
    await db.flush()

    if wants_primary:
        for other in existing_accounts:
            if other.is_primary:
                other.is_primary = False
        await db.flush()
        created.is_primary = True
        await db.flush()

    acct.company_bank_account_id = created.id
    acct.company_bank_account = created
    acct.updated_at = utc_now()
    await db.flush()
    return acct, created, True


async def _resolve_truncated_entry_reference(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    acct: BankConnectedAccount,
    tx_id: str,
) -> str:
    """Recover an untruncated ZTL ``transactionId`` from the archived sync snapshot.

    Rows synced before ``bank_statement_line.bank_reference`` was widened from
    ``VARCHAR(128)`` to ``TEXT`` truncated opaque encrypted ``enc!!`` ZTL IDs
    at 128 characters. Because ``canonical_entries_snapshot_bytes`` archived
    every full ``transactionId`` in ``BankStatementFile`` (``camt_version ==
    'ztl-v2'``), we can recover the exact ID on demand and heal the stored row
    so live ``/entries/{transactionId}/details`` works immediately even before
    the next AIS sync runs.
    """
    if (
        storage is None
        or acct.company_bank_account_id is None
        or len(tx_id) != LEGACY_BANK_REFERENCE_LENGTH
    ):
        return tx_id

    lines = list(
        (
            await db.scalars(
                select(BankStatementLine)
                .where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.bank_account_id == acct.company_bank_account_id,
                    BankStatementLine.bank_reference == tx_id,
                )
                .options(selectinload(BankStatementLine.statement).selectinload(BankStatement.file))
            )
        ).all()
    )
    if len(lines) != 1:
        return tx_id

    line = lines[0]
    stmt_file = line.statement.file if line.statement is not None else None
    if stmt_file is None or stmt_file.camt_version != "ztl-v2":
        return tx_id

    try:
        raw_bytes = await storage.load(stmt_file.storage_key)
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        logger.warning(
            "Could not load archived ZTL snapshot %s while resolving truncated transaction ID",
            stmt_file.id,
        )
        return tx_id

    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return tx_id

    candidates = sorted(
        {
            raw_id.strip()
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(raw_id := entry.get("transactionId"), str)
            and len(raw_id.strip()) > len(tx_id)
            and raw_id.strip().startswith(tx_id)
        }
    )
    if len(candidates) > 1:
        candidates = [c for c in candidates if f"ref:{c}"[:160] == line.dedup_key]
    if len(candidates) != 1:
        return tx_id

    resolved = candidates[0]
    line.bank_reference = _cut(resolved, MAX_BANK_REFERENCE_LENGTH)
    await db.flush()
    return resolved


def _format_entry_details_payload(
    *,
    acct: BankConnectedAccount,
    raw: dict[str, Any],
    fallback_tx_id: str,
) -> dict[str, Any]:
    """Normalise an ASPSP / archived ZTL entry dict into the entry-details response shape."""
    posted_raw = raw.get("postedAmount")
    posted: dict[str, Any] = posted_raw if isinstance(posted_raw, dict) else {}
    remit_raw = raw.get("remittanceInformation")
    remit: dict[str, Any] = remit_raw if isinstance(remit_raw, dict) else {}
    amount_val = ztl._parse_decimal(posted.get("amount"))
    unstructured_raw = remit.get("unstructured")
    if isinstance(unstructured_raw, list):
        unstructured: list[str] = [str(item) for item in unstructured_raw if item is not None]
    elif isinstance(unstructured_raw, str) and unstructured_raw.strip():
        unstructured = [unstructured_raw.strip()]
    else:
        unstructured = []

    return {
        "connected_account_id": acct.id,
        "transaction_id": str(raw.get("transactionId") or fallback_tx_id),
        "status": str(raw.get("status") or "").strip() or None,
        "type": str(raw.get("type") or "").strip() or None,
        "amount": str(amount_val) if amount_val is not None else None,
        "currency": str(posted.get("currency") or acct.currency or "NOK").strip().upper(),
        "booking_date": str(raw.get("bookingDateTime") or "").strip() or None,
        "value_date": str(raw.get("valueDateTime") or "").strip() or None,
        "purpose_text": str(raw.get("purposeText") or "").strip() or None,
        "remittance_reference": str(remit.get("reference") or "").strip() or None,
        "remittance_unstructured": unstructured,
        "creditor": raw.get("creditor") if isinstance(raw.get("creditor"), dict) else None,
        "debtor": raw.get("debtor") if isinstance(raw.get("debtor"), dict) else None,
        "end_to_end_id": str(raw.get("endToEndId") or "").strip() or None,
        "details": raw,
    }


async def get_stored_connected_account_entry_details(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    transaction_id: str,
    storage: DocumentStorage | None = None,
) -> dict[str, Any]:
    """Read stored bank transaction details from DB / archived sync snapshot (strictly read-only).

    Never calls the live PSD2/ZTL API and never writes to the database.
    """
    await require_plan_access(db, company=company)
    tx_id = transaction_id.strip()
    if not tx_id:
        raise InvalidOpenBankingRequestError("Transaksjons-ID mangler.")
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    if acct.company_bank_account_id is None:
        raise OpenBankingNotFoundError("Fant ikke banktransaksjonen i lagrede kontoutskrifter.")

    line = await db.scalar(
        select(BankStatementLine)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == acct.company_bank_account_id,
            or_(
                BankStatementLine.bank_reference == tx_id,
                BankStatementLine.dedup_key == f"ref:{tx_id}"[:160],
                BankStatementLine.end_to_end_id == tx_id,
            ),
        )
        .options(selectinload(BankStatementLine.statement).selectinload(BankStatement.file))
        .order_by(BankStatementLine.id.desc())
        .limit(1)
    )
    if line is None:
        raise OpenBankingNotFoundError("Fant ikke banktransaksjonen i lagrede kontoutskrifter.")

    stmt_file = line.statement.file if line.statement is not None else None
    if (
        storage is not None
        and stmt_file is not None
        and open_banking.is_psd2_statement_format(stmt_file.camt_version)
    ):
        try:
            raw_bytes = await storage.load(stmt_file.storage_key)
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            payload = None
        entries = payload.get("entries") if isinstance(payload, dict) else None
        if isinstance(entries, list):
            exact = next(
                (
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and isinstance(raw_id := entry.get("transactionId"), str)
                    and raw_id.strip() == tx_id
                ),
                None,
            )
            if exact is None and len(tx_id) == LEGACY_BANK_REFERENCE_LENGTH:
                prefix_matches = [
                    entry
                    for entry in entries
                    if isinstance(entry, dict)
                    and isinstance(raw_id := entry.get("transactionId"), str)
                    and raw_id.strip().startswith(tx_id)
                ]
                if len(prefix_matches) > 1:
                    prefix_matches = [
                        entry
                        for entry in prefix_matches
                        if f"ref:{str(entry.get('transactionId', '')).strip()}"[:160]
                        == line.dedup_key
                    ]
                if len(prefix_matches) == 1:
                    exact = prefix_matches[0]
            if exact is not None:
                return _format_entry_details_payload(
                    acct=acct,
                    raw=exact,
                    fallback_tx_id=tx_id,
                )

    is_credit = line.direction is CashFlowDirection.INN
    counterparty_obj = {"name": line.counterparty_name} if line.counterparty_name else None
    stored_raw: dict[str, Any] = {
        "source": "stored",
        "bank_statement_line_id": line.id,
        "transactionId": line.bank_reference or tx_id,
        "status": "Booked",
        "type": "Credit" if is_credit else "Debit",
        "bookingDateTime": line.booking_date.isoformat(),
        "valueDateTime": line.value_date.isoformat() if line.value_date is not None else None,
        "postedAmount": {
            "amount": str(line.amount),
            "currency": (line.currency or acct.currency or "NOK").strip().upper(),
        },
    }
    return {
        "connected_account_id": acct.id,
        "transaction_id": line.bank_reference or tx_id,
        "status": "Booked",
        "type": "Credit" if is_credit else "Debit",
        "amount": str(line.amount),
        "currency": (line.currency or acct.currency or "NOK").strip().upper(),
        "booking_date": line.booking_date.isoformat(),
        "value_date": line.value_date.isoformat() if line.value_date is not None else None,
        "purpose_text": line.additional_info,
        "remittance_reference": line.kid,
        "remittance_unstructured": [line.remittance] if line.remittance else [],
        "creditor": counterparty_obj if not is_credit else None,
        "debtor": counterparty_obj if is_credit else None,
        "end_to_end_id": line.end_to_end_id,
        "details": stored_raw,
    }


async def fetch_connected_account_entry_details(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    transaction_id: str,
    psu: PsuContext | None = None,
    storage: DocumentStorage | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> dict[str, Any]:
    """Fetch extended ASPSP details for one bank transaction on a connected PSD2 account."""
    await require_plan_access(db, company=company)
    tx_id = transaction_id.strip()
    if not tx_id:
        raise InvalidOpenBankingRequestError("Transaksjons-ID mangler.")
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    consent = acct.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status not in ACTIVE_CONSENT_STATUSES
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    resolved_tx_id = await _resolve_truncated_entry_reference(
        db,
        storage,
        company=company,
        acct=acct,
        tx_id=tx_id,
    )
    raw = await client.get_account_entry_details(
        consent_id=consent.external_consent_id,
        account_id=acct.external_account_id,
        transaction_id=resolved_tx_id,
        psu=psu,
    )
    return _format_entry_details_payload(
        acct=acct,
        raw=raw,
        fallback_tx_id=resolved_tx_id,
    )
