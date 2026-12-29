"""Asset impairment write-downs (nedskrivning, regnskapsloven § 5-3).

Split out of :mod:`myntos.domain.anlegg.regnskapsmessig` to keep each module
focused and under the modularity limit. All symbols remain re-exported from
:mod:`myntos.domain.anlegg.regnskapsmessig`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.anlegg import avskrivning, register
from myntos.domain.anlegg.errors import (
    AccountingEventNotFoundError,
    FixedAssetNotFoundError,
    InvalidFixedAssetError,
)
from myntos.domain.anlegg.models import FixedAsset, FixedAssetAccountingEvent
from myntos.domain.anlegg.rules import WRITEDOWN_ACCOUNT, ZERO
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import WRITEDOWN_VOUCHER_TYPE
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine

if TYPE_CHECKING:
    from myntos.domain.anlegg.regnskapsmessig import AccountingEventView


async def post_writedown(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    event_date: date,
    amount: Decimal,
    reason: str,
    created_by_user_id: int | None = None,
) -> AccountingEventView:
    """Post a write-down (Dr 6050 / Cr asset in AVSKR), leaving tax saldogruppe untouched."""
    from myntos.domain.anlegg.regnskapsmessig import (
        _DESCRIPTION_LENGTH,
        _MAX_REASON_LENGTH,
        EVENT_WRITEDOWN,
        _event_view,
        carrying_value_on,
        get_event,
    )

    # Canonical anlegg lock order: Company -> FixedAsset -> FinancialYear -> Journal.
    # Locking Company FOR UPDATE prevents saldo-method write-downs from racing
    # with concurrent annual tax depreciation (avskrivning.post) on a prior year.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    if not register._is_valid_pg_int32(asset_id):
        raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
    register._reject_control_chars(reason, multiline=True)
    await db.execute(
        select(FixedAsset.id)
        .where(FixedAsset.id == asset_id, FixedAsset.company_id == company.id)
        .with_for_update()
    )
    asset = await register.get_asset(db, company=company, asset_id=asset_id, populate_existing=True)
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise InvalidFixedAssetError(
            "oppgi en skriftlig årsak til verdifallet for nedskrivningen (regnskapsloven § 5-3)"
        )
    if len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")
    checked_amount = register._money(amount, "nedskrivningsbeløpet")
    if checked_amount <= ZERO:
        raise InvalidFixedAssetError("nedskrivningsbeløpet må være større enn null")
    if event_date < asset.acquired_on:
        raise InvalidFixedAssetError(
            "nedskrivningsdatoen kan ikke være før driftsmidlet ble levert"
        )
    if asset.disposed_on is not None and event_date > asset.disposed_on:
        raise InvalidFixedAssetError(
            "nedskrivningsdatoen kan ikke være etter at driftsmidlet hadde avgang"
        )

    await ledger_service.ensure_financial_year(db, company, event_date.year, on=event_date)

    carrying_at_date = await carrying_value_on(
        db, company=company, asset=asset, as_of=event_date, populate_existing=True
    )
    carrying_all_time = await carrying_value_on(
        db, company=company, asset=asset, as_of=date.max, populate_existing=True
    )
    current_carrying = min(carrying_at_date, carrying_all_time)
    if checked_amount > current_carrying:
        raise InvalidFixedAssetError(
            f"nedskrivningen ({_kroner(checked_amount)} kr) overstiger bokført "
            f"regnskapsmessig verdi ({_kroner(current_carrying)} kr). Et driftsmiddel kan ikke "
            "nedskrives under 0,00 kr"
        )

    from myntos.domain.ledger import kontoplan

    expense_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=WRITEDOWN_ACCOUNT
    )
    if not expense_account.is_active:
        raise InactiveAccountError(
            f"konto {expense_account.account_number} er deaktivert. "
            "Aktiver den i kontoplanen før bokføring"
        )
    asset_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == asset.account_number
        )
    )
    if asset_account is None:
        raise InvalidFixedAssetError(
            f"konto {asset.account_number} finnes ikke i kontoplanen for selskapet"
        )
    if not asset_account.is_active:
        raise InactiveAccountError(
            f"konto {asset_account.account_number} er deaktivert. "
            "Aktiver den i kontoplanen før bokføring"
        )

    journal = await avskrivning._journal(db, company)
    description = f"Nedskrivning {asset.description}: {cleaned_reason}"[:_DESCRIPTION_LENGTH]
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, event_date.year),
        financial_year=event_date.year,
        period=event_date.month,
        transaction_date=event_date,
        gl_posting_date=event_date,
        description=description,
        voucher_type=WRITEDOWN_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [
        TransactionLine(
            record_id="1",
            account=expense_account,
            description=description,
            debit=checked_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=asset_account,
            description=description,
            debit=ZERO,
            credit=checked_amount,
        ),
    ]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    ev = FixedAssetAccountingEvent(
        company_id=company.id,
        asset_id=asset.id,
        event_type=EVENT_WRITEDOWN,
        event_date=event_date,
        period_year=event_date.year,
        period_month=event_date.month,
        amount=checked_amount,
        expense_account_number=WRITEDOWN_ACCOUNT,
        asset_account_number=asset.account_number,
        reason=cleaned_reason,
        transaction_pk=transaction.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(ev)
    await db.flush()
    loaded = await get_event(db, company=company, event_id=ev.id)
    return _event_view(loaded)


async def reverse_writedown(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    event_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> tuple[Transaction, AccountingEventView]:
    """Reverse a posted impairment write-down on ``asset_id`` with a written reason."""
    from myntos.domain.anlegg.regnskapsmessig import (
        _DESCRIPTION_LENGTH,
        _MAX_REASON_LENGTH,
        EVENT_WRITEDOWN,
        _event_view,
        get_event,
    )

    # Canonical anlegg lock order: Company -> FixedAsset ->
    # FixedAssetAccountingEvent -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    if not register._is_valid_pg_int32(asset_id):
        raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
    if not register._is_valid_pg_int32(event_id):
        raise AccountingEventNotFoundError(
            "finner ikke den regnskapsmessige avskrivnings- eller nedskrivningshendelsen"
        )
    register._reject_control_chars(reason, multiline=True)
    asset = await register.get_asset(
        db, company=company, asset_id=asset_id, for_update=True, populate_existing=True
    )
    await db.execute(
        select(FixedAssetAccountingEvent.id)
        .where(
            FixedAssetAccountingEvent.id == event_id,
            FixedAssetAccountingEvent.company_id == company.id,
            FixedAssetAccountingEvent.asset_id == asset.id,
        )
        .with_for_update()
    )
    event = await get_event(
        db,
        company=company,
        event_id=event_id,
        event_type=EVENT_WRITEDOWN,
        asset_id=asset.id,
        populate_existing=True,
    )
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise InvalidFixedAssetError(
            "oppgi en skriftlig begrunnelse for reversering av nedskrivningen"
        )
    if len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")
    if event.reversal_transaction_pk is not None:
        raise AlreadyReversedError("denne nedskrivningen er allerede reversert")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
    )
    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    desc = (
        f"Reversering av nedskrivning {original.transaction_id} ({asset.description}): "
        f"{cleaned_reason}"
    )[:_DESCRIPTION_LENGTH]
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, original.financial_year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=desc,
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    event.reversal_transaction_pk = reversal.id
    event.reversal_transaction = reversal
    event.reversal_reason = cleaned_reason
    await db.flush()
    return reversal, _event_view(event)
