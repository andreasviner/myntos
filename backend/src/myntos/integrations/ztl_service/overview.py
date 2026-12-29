"""Single-round-trip live PSD2 overview for dashboard and cash visibility."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.integrations import (
    open_banking,
    ztl,
)

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_PAYMENT_STATUSES,
    ExpiringConsentSummary,
    OpenBankingOverview,
    _normalise_bban,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .gating import get_payment_fee_status
from .onboarding import get_onboarding_capabilities

# --- Single-round-trip live PSD2 overview (dashboard & cash visibility) --------


async def get_open_banking_overview(
    db: AsyncSession,
    *,
    company: Company,
    now: datetime | None = None,
) -> OpenBankingOverview:
    """Return a fast, DB-only overview of live PSD2 balances and pending actions.

    Makes zero external HTTP requests so the signed-in dashboard can fetch live
    balances, expiring-consent alerts, four-eyes payment approval counts,
    completed-unbooked payment counts, and unmatched bank lines in one round trip.
    Every query filters strictly on ``company.id``.
    """
    ref_now = as_utc(now or utc_now())
    configured = ztl.resolve_credentials() is not None
    environment = ztl.resolve_environment()

    caps = await get_onboarding_capabilities(db, company=company)
    onboarding_status = (
        "Accepted" if caps.ais_ready else (caps.latest.status if caps.latest is not None else None)
    )

    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(
                BankConsent.company_id == company.id,
                BankConsent.provider == OpenBankingProviderCode.ZTL.value,
            )
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )

    non_revoked_ids = [c.id for c in consents if c.status != BankConsentStatus.TILBAKEKALT.value]
    candidate_accounts: list[BankConnectedAccount] = []
    if non_revoked_ids:
        candidate_accounts = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_(non_revoked_ids),
                )
                .options(
                    selectinload(BankConnectedAccount.consent),
                    selectinload(BankConnectedAccount.company_bank_account),
                )
                .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
            )
        )

    evaluated_consents = open_banking.evaluate_company_consents(
        consents, connected_accounts=candidate_accounts, now=ref_now
    )
    active_consent_ids: set[int] = set()
    expiring_consents: list[ExpiringConsentSummary] = []
    for consent, health in evaluated_consents:
        if health.effective_status in ACTIVE_CONSENT_STATUSES:
            active_consent_ids.add(consent.id)
        if health.needs_renewal_reminder:
            expiring_consents.append(
                ExpiringConsentSummary(
                    consent_id=consent.id,
                    bank_name=consent.bank_name,
                    bic=consent.bic,
                    effective_status=health.effective_status,
                    expires_at=consent.expires_at,
                    days_until_expiry=health.days_until_expiry,
                    renewal_message=health.renewal_message,
                )
            )

    active_accounts = [acct for acct in candidate_accounts if acct.consent_id in active_consent_ids]

    # Deduplicate overlapping active consents covering the same physical bank account
    # (e.g. during the 14-day utlop_snart early-renewal window) so NOK totals are never
    # double-counted. Prefer ``aktiv`` over ``utlop_snart``, then newest connected row.
    consent_status_by_id = {c.id: h.effective_status for c, h in evaluated_consents}
    dedup_accounts: dict[tuple[str, int | str], tuple[tuple[int, int], BankConnectedAccount]] = {}
    for acct in active_accounts:
        acct_key: tuple[str, int | str]
        if acct.company_bank_account_id is not None:
            acct_key = ("ba", acct.company_bank_account_id)
        else:
            norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
            acct_key = ("num", norm) if norm else ("id", acct.id)
        eff_status = consent_status_by_id.get(acct.consent_id, "")
        rank = (2 if eff_status == "aktiv" else 1, acct.id)
        prev = dedup_accounts.get(acct_key)
        if prev is None or rank > prev[0]:
            dedup_accounts[acct_key] = (rank, acct)

    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False
    for _, acct in dedup_accounts.values():
        ccy = (acct.balance_currency or acct.currency or "NOK").strip().upper()
        if ccy != "NOK":
            continue
        if acct.booked_balance is not None:
            booked_sum += Decimal(str(acct.booked_balance)).quantize(ORE)
            has_booked = True
        if acct.available_balance is not None:
            avail_sum += Decimal(str(acct.available_balance)).quantize(ORE)
            has_avail = True

    total_booked_nok = booked_sum.quantize(ORE) if has_booked else None
    total_available_nok = avail_sum.quantize(ORE) if has_avail else None

    instr_rows = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                or_(
                    BankPaymentInstruction.status.notin_(tuple(FINAL_PAYMENT_STATUSES)),
                    (BankPaymentInstruction.status == "Completed")
                    & BankPaymentInstruction.settled_transaction_pk.is_(None),
                ),
            )
            .options(selectinload(BankPaymentInstruction.payment_batch_item))
        )
    )

    pending_approvals_count = 0
    partly_signed_count = 0
    in_progress_count = 0
    completed_unbooked_count = 0
    for instr in instr_rows:
        st = instr.status
        if st == "Unsigned":
            pending_approvals_count += 1
        elif st == "PartlySigned":
            partly_signed_count += 1
        elif st == "Completed":
            if instr.settled_transaction_pk is None and bank_service.psd2_instruction_can_book(
                instr
            ):
                completed_unbooked_count += 1
        elif st not in FINAL_PAYMENT_STATUSES:
            in_progress_count += 1

    linked_ba_ids = sorted(
        {
            acct.company_bank_account_id
            for acct in active_accounts
            if acct.company_bank_account_id is not None
        }
    )
    if linked_ba_ids:
        unmatched_bank_lines_count = int(
            await db.scalar(
                select(func.count(BankStatementLine.id)).where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.bank_account_id.in_(linked_ba_ids),
                    ~bank_service.is_line_matched_clause(),
                )
            )
            or 0
        )
    else:
        unmatched_bank_lines_count = 0

    fee_status = await get_payment_fee_status(db, company=company, limit=0)

    return OpenBankingOverview(
        configured=configured,
        environment=environment,
        onboarding_status=onboarding_status,
        active_consents_count=len(active_consent_ids),
        expiring_consents=tuple(expiring_consents),
        connected_accounts=tuple(active_accounts),
        total_booked_nok=total_booked_nok,
        total_available_nok=total_available_nok,
        pending_approvals_count=pending_approvals_count,
        partly_signed_count=partly_signed_count,
        in_progress_count=in_progress_count,
        completed_unbooked_count=completed_unbooked_count,
        unmatched_bank_lines_count=unmatched_bank_lines_count,
        fee_agreement_accepted=fee_status.accepted,
        fee_agreement_required=fee_status.fee_agreement_required,
        unbilled_fee_total_nok=fee_status.unbilled_total_excl_vat,
        fee_billing_threshold_nok=fee_status.billing_threshold_nok,
    )
