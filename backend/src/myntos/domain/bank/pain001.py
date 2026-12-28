"""ISO 20022 ``pain.001.001.03`` payment file builder, two-person approval workflow,
and ``pain.002.001.03`` bank payment status report parser (remittering).

Builds Norwegian domestic (BBAN/KID/NURG/SALA/TAXS) and SEPA (IBAN/EUR)
``CstmrCdtTrfInitn`` XML files from:

1. Open supplier invoices on account ``2400``
   (:class:`~myntos.domain.leverandor.models.SupplierInvoice`),
2. Posted payroll runs (:class:`~myntos.domain.lonn.models.PayrollRun`: employee net salaries
   plus direct Skatteetaten ``forskuddstrekk`` to account ``76940524802`` per the 2026
   «Fremtidens innkreving» rules), and
3. Manual tax, MVA, or custom payment lines.

Every Norwegian 11-digit account number is mod-11 verified before persisting and again
before XML emission. Every KID is validated against MOD10/MOD11 and emitted inside
``Strd/CdtrRefInf/Ref`` (never mixed with ``Ustrd`` on Norwegian domestic KID transfers).
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidPain002Error,
    InvalidPaymentBatchError,
    PaymentBatchNotFoundError,
    PaymentBatchStateError,
    SelfApprovalForbiddenError,
)
from myntos.domain.bank.pain001_guards import (
    EXPORTED_OR_SENT_BATCH_STATUSES,
    INACTIVE_PSD2_PAYMENT_STATUSES,
    OPEN_BATCH_STATUSES,
    ActivePayrollRecipient,
    OutgoingPaymentConflict,
    active_payroll_recipients_for_run,
    batch_was_exported_as_pain001,
    find_batch_active_psd2_instructions,
    find_outgoing_payroll_payment,
    find_outgoing_supplier_invoice_payment,
    normalize_payment_account_key,
    payroll_recipient_matches,
    raise_batch_conflict,
)
from myntos.domain.bank.pain001_xml import (
    PAIN001_NAMESPACE,
    ParsedPain002Report,
    ParsedPain002TxStatus,
    build_pain001_xml,
    parse_pain002,
    validate_creditor_account,
)
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import (
    validate_bank_account,
    validate_bic,
)
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import (
    BankAccountNotFoundError,
    InvalidBankAccountError,
    InvalidCountryCodeError,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.errors import PayrollRunNotFoundError
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus

__all__ = [
    "EXPORTED_OR_SENT_BATCH_STATUSES",
    "INACTIVE_PSD2_PAYMENT_STATUSES",
    "MAX_BATCH_ITEMS",
    "OPEN_BATCH_STATUSES",
    "PAIN001_NAMESPACE",
    "SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT",
    "SKATTEETATEN_NAME",
    "ActivePayrollRecipient",
    "ManualPaymentInput",
    "OutgoingPaymentConflict",
    "ParsedPain002Report",
    "ParsedPain002TxStatus",
    "SupplierItemInput",
    "active_payroll_recipients_for_run",
    "apply_pain002_status_report",
    "approve_payment_batch",
    "batch_was_exported_as_pain001",
    "build_pain001_xml",
    "create_payment_batch",
    "export_payment_batch_pain001",
    "find_batch_active_psd2_instructions",
    "find_outgoing_payroll_payment",
    "find_outgoing_supplier_invoice_payment",
    "get_payment_batch",
    "list_payment_batches",
    "normalize_payment_account_key",
    "parse_pain002",
    "payroll_recipient_matches",
    "validate_creditor_account",
]

# Skatteetaten's direct withholding-tax collection account (effective 2026-01-01).
SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT = "76940524802"
SKATTEETATEN_NAME = "Skatteetaten"

MAX_BATCH_ITEMS = 500

# ISO 20022 pain.002 status code classification.
_SETTLED_CODES = frozenset({"ACSC", "ACCC"})
_ACCEPTED_CODES = frozenset({"ACCP", "ACSP", "ACTC", "ACWC", "PDNG", "RCVD"})
_REJECTED_CODES = frozenset({"RJCT", "CANC"})


@dataclass(frozen=True)
class SupplierItemInput:
    """Optional overrides when adding a supplier invoice to a payment batch."""

    supplier_invoice_id: int
    amount: Decimal | None = None
    creditor_account: str | None = None
    creditor_bic: str | None = None
    creditor_country: str | None = None
    use_message: bool = False
    remittance_info: str | None = None


@dataclass(frozen=True)
class ManualPaymentInput:
    """Manual tax, MVA, or custom payment line inside a payment batch."""

    item_kind: PaymentItemKind
    creditor_name: str
    creditor_account: str
    amount: Decimal
    currency: str = camt.NOK
    creditor_bic: str | None = None
    creditor_country: str = "NO"
    kid: str | None = None
    remittance_info: str | None = None
    due_date: date | None = None


# --- Account & remittance validation --------------------------------------------


def _clean_kid(raw_kid: str | None) -> str | None:
    if raw_kid is None:
        return None
    cleaned = raw_kid.strip()
    if not cleaned:
        return None
    if not kid_module.is_valid(cleaned):
        raise InvalidPaymentBatchError(
            f"KID «{cleaned}» har ugyldig format eller feil kontrollsiffer (MOD10/MOD11)"
        )
    return cleaned


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed[:max_len] if collapsed else None


def _clean_country(raw_country: str | None) -> str:
    if raw_country is None or not raw_country.strip():
        return "NO"
    try:
        return validate_country_code(raw_country)
    except InvalidCountryCodeError as error:
        raise InvalidPaymentBatchError(str(error)) from error


def _clean_bic(raw_bic: str | None) -> str | None:
    if raw_bic is None or not raw_bic.strip():
        return None
    try:
        return validate_bic(raw_bic)
    except InvalidBankAccountError as error:
        raise InvalidPaymentBatchError(str(error)) from error


# --- DB workflow services -------------------------------------------------------


def _generate_batch_reference(execution_date: date, *, is_test: bool = False) -> str:
    prefix = "TEST-MYNTOS" if is_test else "MYNTOS"
    return f"{prefix}-{execution_date.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"[:35]


def _make_end_to_end(prefix: str, ordinal: int) -> str:
    return f"{prefix}-{ordinal:04d}"[:35]


async def create_payment_batch(
    db: AsyncSession,
    *,
    company: Company,
    source_bank_account_id: int,
    execution_date: date,
    created_by_user_id: int | None,
    require_two_person_approval: bool = True,
    note: str | None = None,
    supplier_invoice_ids: Sequence[int] = (),
    supplier_items: Sequence[SupplierItemInput] = (),
    payroll_run_id: int | None = None,
    include_forskuddstrekk: bool = True,
    forskuddstrekk_kid: str | None = None,
    manual_items: Sequence[ManualPaymentInput] = (),
) -> PaymentBatch:
    """Create a draft ISO 20022 payment batch from supplier invoices, payroll, or manual lines."""
    source_account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == source_bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if source_account is None:
        raise BankAccountNotFoundError("finner ikke bankkontoen for betaling")
    if getattr(source_account, "account_kind", "norsk_bank") != "norsk_bank":
        raise InvalidPaymentBatchError(
            "remittering (pain.001) krever en norsk bankkonto som avsenderkonto"
        )
    validate_bank_account(source_account.account)

    # Combine supplier_invoice_ids + explicit supplier_items, rejecting duplicate invoices.
    supplier_inputs: list[SupplierItemInput] = []
    seen_supp_ids: set[int] = set()
    for s_in in supplier_items:
        if s_in.supplier_invoice_id in seen_supp_ids:
            raise InvalidPaymentBatchError(
                "samme leverandørfaktura kan ikke legges inn flere ganger i samme betalingsbunt"
            )
        supplier_inputs.append(s_in)
        seen_supp_ids.add(s_in.supplier_invoice_id)
    for inv_id in supplier_invoice_ids:
        if inv_id not in seen_supp_ids:
            supplier_inputs.append(SupplierItemInput(supplier_invoice_id=inv_id))
            seen_supp_ids.add(inv_id)

    batch_ref = _generate_batch_reference(execution_date, is_test=company.is_test)
    built_items: list[PaymentBatchItem] = []
    source_kinds: set[str] = set()

    # 1. Open supplier invoices (2400)
    if supplier_inputs:
        source_kinds.add(PaymentBatchKind.LEVERANDOR.value)
        await db.execute(
            select(SupplierInvoice.id)
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.id.in_(sorted(seen_supp_ids)),
            )
            .order_by(SupplierInvoice.id.asc())
            .with_for_update()
        )
        loaded_invoices: list[SupplierInvoice] = []
        for s_in in supplier_inputs:
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=s_in.supplier_invoice_id
            )
            loaded_invoices.append(inv)
        settlements = await leverandor_service.settlements(
            db, company=company, invoices=loaded_invoices
        )
        inv_by_id = {inv.id: inv for inv in loaded_invoices}
        for s_in in supplier_inputs:
            inv = inv_by_id[s_in.supplier_invoice_id]
            if inv.is_credit_note:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er en kreditnota og kan ikke "
                    "remitteres"
                )
            st = settlements[inv.id]
            if st.reversed_by_voucher_id is not None:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er reversert og kan ikke remitteres"
                )
            if st.outstanding <= ZERO:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt"
                )
            pay_amount = (
                s_in.amount.quantize(ORE)
                if s_in.amount is not None
                else st.outstanding.quantize(ORE)
            )
            if pay_amount <= ZERO or pay_amount > st.outstanding:
                raise InvalidPaymentBatchError(
                    f"betalingsbeløpet for leverandørfaktura {inv.invoice_number} må være mellom "
                    f"0,01 kr og gjenstående beløp ({st.outstanding:.2f} kr)"
                )
            raw_acct = s_in.creditor_account or inv.supplier_bank_account
            if not raw_acct:
                raise InvalidPaymentBatchError(
                    f"leverandørfaktura {inv.invoice_number} ({inv.party.name}) mangler "
                    "leverandørens kontonummer"
                )
            country = _clean_country(s_in.creditor_country or inv.party.country)
            norm_acct, _ = validate_creditor_account(raw_acct, country=country)
            from myntos.domain.attestering import service as attestering_service

            await attestering_service.assert_supplier_invoice_approved_for_payment(
                db, company, inv, payment_account=norm_acct
            )
            bic_val = _clean_bic(s_in.creditor_bic)
            # Run duplicate cross-channel and open-batch guard after field validation
            # so malformed input (e.g. bad BIC/account) still yields 422.
            conflict = await find_outgoing_supplier_invoice_payment(
                db,
                company_id=company.id,
                supplier_invoice_id=inv.id,
                include_open_batches=True,
                invoice_total=inv.gross_amount,
                requested_amount=pay_amount,
            )
            if conflict is not None:
                raise_batch_conflict(conflict, subject_nb=f"leverandørfaktura {inv.invoice_number}")
            kid_val: str | None = None
            remit: str | None = None
            explicit_remit = (s_in.remittance_info or "").strip()
            force_message = s_in.use_message or bool(explicit_remit)
            if (
                not force_message
                and inv.payment_reference
                and kid_module.is_valid(inv.payment_reference)
            ):
                kid_val = inv.payment_reference.strip()
            elif explicit_remit:
                remit = _clean_text(explicit_remit, max_len=140)
            elif force_message:
                remit = _clean_text(f"Faktura {inv.invoice_number}", max_len=140)
            else:
                remit = _clean_text(
                    inv.payment_reference or f"Faktura {inv.invoice_number}",
                    max_len=140,
                )
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(f"SUP-{inv.id}", len(built_items) + 1),
                    item_kind=PaymentItemKind.LEVERANDORFAKTURA.value,
                    creditor_name=inv.party.name[:140],
                    creditor_account=norm_acct,
                    creditor_bic=bic_val,
                    creditor_country=country,
                    amount=pay_amount,
                    currency=(inv.currency or camt.NOK).upper(),
                    kid=kid_val,
                    remittance_info=remit,
                    due_date=inv.due_date,
                    supplier_invoice_id=inv.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    # 2. Posted payroll run (nettolønn + Skatteetaten forskuddstrekk 76940524802)
    if payroll_run_id is not None:
        source_kinds.add(PaymentBatchKind.LONN.value)
        run = await db.scalar(
            select(PayrollRun)
            .where(
                PayrollRun.id == payroll_run_id,
                PayrollRun.company_id == company.id,
            )
            .options(selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee))
            .with_for_update()
        )
        if run is None:
            raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
        if run.status != PayrollRunStatus.BOKFORT.value:
            raise PaymentBatchStateError(
                "lønnskjøringen må være bokført før utbetaling kan legges i remitteringsbunt"
            )
        salary_accounts: list[str] = []
        salary_employee_ids: list[int] = []
        for line in run.lines:
            if line.net_pay <= ZERO:
                continue
            emp_acct = line.employee.bank_account if line.employee is not None else None
            if not emp_acct:
                raise InvalidPaymentBatchError(
                    f"ansatt {line.employee_name} mangler registrert bankkontonummer "
                    "for lønnsutbetaling"
                )
            norm_emp_acct, _ = validate_creditor_account(emp_acct, country="NO")
            salary_accounts.append(norm_emp_acct)
            if line.employee_id is not None:
                salary_employee_ids.append(line.employee_id)
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(
                        f"LONN-{run.period}-{line.employee_id}", len(built_items) + 1
                    ),
                    item_kind=PaymentItemKind.NETTOLONN.value,
                    creditor_name=line.employee_name[:140],
                    creditor_account=norm_emp_acct,
                    creditor_country="NO",
                    amount=line.net_pay.quantize(ORE),
                    currency=camt.NOK,
                    kid=None,
                    remittance_info=f"Lønn {run.period}"[:140],
                    due_date=run.payday,
                    payroll_run_id=run.id,
                    employee_id=line.employee_id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )
        if salary_accounts or salary_employee_ids:
            sal_conflict = await find_outgoing_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=run.id,
                purpose_code="SALA",
                recipient_accounts=salary_accounts,
                recipient_employee_ids=salary_employee_ids,
                include_open_batches=True,
            )
            if sal_conflict is not None:
                raise_batch_conflict(
                    sal_conflict, subject_nb="lønnsutbetalingen for denne lønnskjøringen"
                )
        if include_forskuddstrekk and run.total_forskuddstrekk > ZERO:
            cleaned_tax_kid = _clean_kid(forskuddstrekk_kid)
            tax_conflict = await find_outgoing_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=run.id,
                purpose_code="TAXS",
                include_open_batches=True,
            )
            if tax_conflict is not None:
                raise_batch_conflict(
                    tax_conflict, subject_nb="forskuddstrekk for denne lønnskjøringen"
                )
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end(f"SKATT-{run.period}", len(built_items) + 1),
                    item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                    creditor_name=SKATTEETATEN_NAME,
                    creditor_account=validate_bank_account(SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT),
                    creditor_country="NO",
                    amount=run.total_forskuddstrekk.quantize(ORE),
                    currency=camt.NOK,
                    kid=cleaned_tax_kid,
                    remittance_info=(
                        None
                        if cleaned_tax_kid is not None
                        else (
                            f"Forskuddstrekk {run.period} orgnr {company.orgnr}"
                            if company.orgnr
                            else f"Forskuddstrekk {run.period}"
                        )[:140]
                    ),
                    due_date=run.payday,
                    payroll_run_id=run.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    # 3. Manual tax / MVA / custom payment lines
    if manual_items:
        source_kinds.add(PaymentBatchKind.SKATT_MVA.value)
        for m_item in manual_items:
            name = _clean_text(m_item.creditor_name, max_len=140)
            if not name:
                raise InvalidPaymentBatchError("mottakers navn kan ikke være tomt")
            amount = m_item.amount.quantize(ORE)
            if amount <= ZERO:
                raise InvalidPaymentBatchError(f"beløpet til {name} må være større enn null")
            ccy = m_item.currency.strip().upper()
            if ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
                raise InvalidPaymentBatchError(f"valutaen {ccy} støttes ikke i remitteringsbunt")
            country = _clean_country(m_item.creditor_country)
            norm_acct, _ = validate_creditor_account(m_item.creditor_account, country=country)
            bic_val = _clean_bic(m_item.creditor_bic)
            kid_val = _clean_kid(m_item.kid)
            remit_val = (
                None if kid_val is not None else _clean_text(m_item.remittance_info, max_len=140)
            )
            built_items.append(
                PaymentBatchItem(
                    company_id=company.id,
                    end_to_end_id=_make_end_to_end("MAN", len(built_items) + 1),
                    item_kind=m_item.item_kind.value,
                    creditor_name=name,
                    creditor_account=norm_acct,
                    creditor_bic=bic_val,
                    creditor_country=country,
                    amount=amount,
                    currency=ccy,
                    kid=kid_val,
                    remittance_info=remit_val,
                    due_date=m_item.due_date,
                    status=PaymentItemStatus.VENTER.value,
                )
            )

    if not built_items:
        raise InvalidPaymentBatchError(
            "velg minst en leverandørfaktura, en bokført lønnskjøring "
            "eller en manuell betalingslinje"
        )
    if len(built_items) > MAX_BATCH_ITEMS:
        raise InvalidPaymentBatchError(
            f"en betalingsbunt kan inneholde høyst {MAX_BATCH_ITEMS} betalinger"
        )

    batch_kind = (
        next(iter(source_kinds)) if len(source_kinds) == 1 else PaymentBatchKind.BLANDET.value
    )
    currencies = {item.currency for item in built_items}
    batch_currency = next(iter(currencies)) if len(currencies) == 1 else camt.NOK
    total_amount = sum((item.amount for item in built_items), ZERO).quantize(ORE)

    batch = PaymentBatch(
        company_id=company.id,
        source_bank_account_id=source_account.id,
        batch_reference=batch_ref,
        batch_kind=batch_kind,
        execution_date=execution_date,
        currency=batch_currency,
        status=PaymentBatchStatus.UTKAST.value,
        require_two_person_approval=require_two_person_approval,
        total_amount=total_amount,
        item_count=len(built_items),
        note=_clean_text(note, max_len=500),
        created_by_user_id=created_by_user_id,
    )
    batch.source_bank_account = source_account
    batch.items = built_items
    db.add(batch)
    await db.flush()
    return batch


async def list_payment_batches(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: PaymentBatchStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[PaymentBatch]:
    """List payment batches for ``company``, newest first."""
    query = (
        select(PaymentBatch)
        .where(PaymentBatch.company_id == company.id)
        .options(
            selectinload(PaymentBatch.items),
            selectinload(PaymentBatch.source_bank_account),
        )
    )
    if status_filter is not None:
        query = query.where(PaymentBatch.status == status_filter.value)
    rows = await db.scalars(
        query.order_by(PaymentBatch.created_at.desc(), PaymentBatch.id.desc())
        .limit(limit)
        .offset(max(0, offset))
    )
    return list(rows)


async def get_payment_batch(db: AsyncSession, *, company: Company, batch_id: int) -> PaymentBatch:
    """Load one payment batch scoped to ``company``, or raise 404."""
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .options(
            selectinload(PaymentBatch.items),
            selectinload(PaymentBatch.source_bank_account),
        )
    )
    if batch is None:
        raise PaymentBatchNotFoundError("finner ikke betalingsbunten")
    return batch


async def approve_payment_batch(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    approver_user_id: int,
) -> PaymentBatch:
    """Approve a draft payment batch, enforcing two-person (four-eyes) control when enabled."""
    locked = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise PaymentBatchNotFoundError("finner ikke betalingsbunten")
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status != PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            f"betalingsbunten har status «{batch.status}» og kan ikke godkjennes på nytt"
        )
    if (
        batch.require_two_person_approval
        and batch.created_by_user_id is not None
        and approver_user_id == batch.created_by_user_id
    ):
        raise SelfApprovalForbiddenError(
            "to-personers godkjenning krever at en annen bruker enn den som opprettet "
            "betalingsbunten godkjenner den"
        )
    # Re-verify attestering rules and open balances on all supplier invoices, plus
    # active posted status on linked payroll runs, under row locks before approving.
    supplier_items = [item for item in batch.items if item.supplier_invoice_id is not None]
    if supplier_items:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.leverandor.models import SupplierInvoice
        from myntos.domain.leverandor.service import SupplierPaymentState

        locked_invs: dict[int, SupplierInvoice] = {}
        locked_outstanding: dict[int, Decimal] = {}
        for inv_id in sorted(
            {item.supplier_invoice_id for item in supplier_items if item.supplier_invoice_id}
        ):
            await db.execute(
                select(SupplierInvoice.id)
                .where(SupplierInvoice.id == inv_id, SupplierInvoice.company_id == company.id)
                .with_for_update()
            )
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id
            )
            settlement = await leverandor_service.settlement_of(db, company=company, invoice=inv)
            if (
                settlement.payment_state is SupplierPaymentState.REVERSERT
                or settlement.outstanding <= ZERO
            ):
                raise PaymentBatchStateError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt eller reversert "
                    "og kan ikke godkjennes for remittering"
                )
            locked_invs[inv_id] = inv
            locked_outstanding[inv_id] = settlement.outstanding
        batch_amount_by_inv: dict[int, Decimal] = {}
        for item in supplier_items:
            if item.supplier_invoice_id is not None:
                inv = locked_invs[item.supplier_invoice_id]
                outstanding = locked_outstanding[item.supplier_invoice_id]
                next_total = batch_amount_by_inv.get(inv.id, ZERO) + item.amount
                if item.amount > outstanding or next_total > outstanding:
                    raise PaymentBatchStateError(
                        f"betalingsbeløpet for leverandørfaktura {inv.invoice_number} "
                        f"({next_total:.2f} kr) overstiger gjenværende utestående "
                        f"({outstanding:.2f} kr) og kan ikke godkjennes"
                    )
                batch_amount_by_inv[inv.id] = next_total
                await attestering_service.assert_supplier_invoice_approved_for_payment(
                    db,
                    company,
                    inv,
                    payment_account=item.creditor_account,
                )
                conflict = await find_outgoing_supplier_invoice_payment(
                    db,
                    company_id=company.id,
                    supplier_invoice_id=inv.id,
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                    invoice_total=inv.gross_amount,
                    requested_amount=item.amount,
                )
                if conflict is not None:
                    raise_batch_conflict(
                        conflict, subject_nb=f"leverandørfaktura {inv.invoice_number}"
                    )
    payroll_ids = sorted({item.payroll_run_id for item in batch.items if item.payroll_run_id})
    if payroll_ids:
        from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus

        for run_id in payroll_ids:
            run = await db.scalar(
                select(PayrollRun)
                .where(PayrollRun.id == run_id, PayrollRun.company_id == company.id)
                .with_for_update()
            )
            if run is None or run.status != PayrollRunStatus.BOKFORT.value:
                raise PaymentBatchStateError(
                    "en lønnskjøring i betalingsbunten er reversert eller ikke bokført lenger"
                )
            run_items = [item for item in batch.items if item.payroll_run_id == run_id]
            sal_items = [
                item for item in run_items if item.item_kind == PaymentItemKind.NETTOLONN.value
            ]
            if sal_items:
                sal_conflict = await find_outgoing_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=run_id,
                    purpose_code="SALA",
                    recipient_accounts=[it.creditor_account for it in sal_items],
                    recipient_employee_ids=[
                        it.employee_id for it in sal_items if it.employee_id is not None
                    ],
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                )
                if sal_conflict is not None:
                    raise_batch_conflict(
                        sal_conflict, subject_nb="lønnsutbetalingen for denne lønnskjøringen"
                    )
            if any(item.item_kind == PaymentItemKind.FORSKUDDSTREKK.value for item in run_items):
                tax_conflict = await find_outgoing_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=run_id,
                    purpose_code="TAXS",
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                )
                if tax_conflict is not None:
                    raise_batch_conflict(
                        tax_conflict, subject_nb="forskuddstrekk for denne lønnskjøringen"
                    )
    now = utc_now()
    batch.approved_by_user_id = approver_user_id
    batch.approved_at = now
    batch.status = PaymentBatchStatus.GODKJENT.value
    await db.flush()
    return batch


async def export_payment_batch_pain001(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    user_id: int | None,
    mark_exported: bool = True,
    confirm_channel_switch: bool = False,
) -> tuple[PaymentBatch, bytes]:
    """Generate ISO 20022 ``pain.001.001.03`` XML for an approved payment batch.

    Refuses exporting a batch that has already been sent via PSD2 (or whose
    underlying invoices/payroll are already on their way out via PSD2 or another
    exported batch) unless ``confirm_channel_switch=True`` is explicitly passed.
    """
    if mark_exported or confirm_channel_switch:
        await db.execute(
            select(PaymentBatch.id)
            .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
            .with_for_update()
        )
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status == PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            "betalingsbunten er fortsatt et utkast og må godkjennes før pain.001-filen "
            "kan lastes ned"
        )
    if batch.status == PaymentBatchStatus.AVVIST.value:
        raise PaymentBatchStateError(
            "betalingsbunten er avvist av banken og kan ikke eksporteres på nytt"
        )

    active_psd2 = await find_batch_active_psd2_instructions(
        db, company_id=company.id, batch_id=batch.id
    )
    sent_via_psd2_only = (
        batch.status == PaymentBatchStatus.SENDT.value and not batch_was_exported_as_pain001(batch)
    )
    if (active_psd2 or sent_via_psd2_only) and not confirm_channel_switch:
        raise PaymentBatchStateError(
            "betalingsbunten er allerede sendt til banken via PSD2. Bekreft kanalbytte "
            "(confirm_channel_switch=true) hvis du likevel vil laste ned en pain.001-fil."
        )

    if batch.status == PaymentBatchStatus.GODKJENT.value and not confirm_channel_switch:
        inv_ids = sorted(
            {item.supplier_invoice_id for item in batch.items if item.supplier_invoice_id}
        )
        inv_map: dict[int, SupplierInvoice] = {}
        if inv_ids:
            inv_rows = await db.scalars(
                select(SupplierInvoice).where(
                    SupplierInvoice.company_id == company.id,
                    SupplierInvoice.id.in_(inv_ids),
                )
            )
            inv_map = {row.id: row for row in inv_rows}
        for item in batch.items:
            if item.supplier_invoice_id is not None:
                inv = inv_map.get(item.supplier_invoice_id)
                conflict = await find_outgoing_supplier_invoice_payment(
                    db,
                    company_id=company.id,
                    supplier_invoice_id=item.supplier_invoice_id,
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                    invoice_total=inv.gross_amount if inv is not None else None,
                    requested_amount=item.amount,
                )
                if conflict is not None:
                    inv_label = (
                        inv.invoice_number if inv is not None else str(item.supplier_invoice_id)
                    )
                    raise_batch_conflict(conflict, subject_nb=f"leverandørfaktura {inv_label}")
            if item.payroll_run_id is not None:
                purpose = (
                    "TAXS" if item.item_kind == PaymentItemKind.FORSKUDDSTREKK.value else "SALA"
                )
                p_conflict = await find_outgoing_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=item.payroll_run_id,
                    purpose_code=purpose,
                    creditor_account=item.creditor_account if purpose == "SALA" else None,
                    recipient_employee_ids=(
                        [item.employee_id]
                        if purpose == "SALA" and item.employee_id is not None
                        else ()
                    ),
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                )
                if p_conflict is not None:
                    subject = (
                        "forskuddstrekk for denne lønnskjøringen"
                        if purpose == "TAXS"
                        else "lønnsutbetalingen for denne lønnskjøringen"
                    )
                    raise_batch_conflict(p_conflict, subject_nb=subject)

    xml_bytes = build_pain001_xml(
        batch=batch,
        company=company,
        source_account=batch.source_bank_account,
        items=batch.items,
    )
    if mark_exported and (
        batch.status == PaymentBatchStatus.GODKJENT.value
        or (confirm_channel_switch and batch.exported_at is None)
    ):
        batch.pain001_sha256 = hashlib.sha256(xml_bytes).hexdigest()
        if batch.status == PaymentBatchStatus.GODKJENT.value:
            batch.status = PaymentBatchStatus.EKSPORTERT.value
        batch.exported_at = utc_now()
        batch.exported_by_user_id = user_id
        await db.flush()
    return batch, xml_bytes


def _item_status_from_code(code: str) -> PaymentItemStatus:
    upper = code.upper()
    if upper in _SETTLED_CODES:
        return PaymentItemStatus.BETALT
    if upper in _REJECTED_CODES:
        return PaymentItemStatus.AVVIST
    if upper in _ACCEPTED_CODES:
        return PaymentItemStatus.AKSEPTERT
    return PaymentItemStatus.VENTER


_TERMINAL_ITEM_STATUSES = frozenset(
    {PaymentItemStatus.BETALT.value, PaymentItemStatus.AVVIST.value}
)


async def apply_pain002_status_report(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    content: bytes,
) -> PaymentBatch:
    """Apply an uploaded ISO 20022 ``pain.002`` status report to ``batch_id``."""
    locked = await db.scalar(
        select(PaymentBatch.id)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise PaymentBatchNotFoundError("finner ikke betalingsbunten")
    batch = await get_payment_batch(db, company=company, batch_id=batch_id)
    if batch.status == PaymentBatchStatus.UTKAST.value:
        raise PaymentBatchStateError(
            "kan ikke registrere pain.002-status før betalingsbunten er godkjent og eksportert"
        )

    report = parse_pain002(content)
    if (
        report.original_message_id is not None
        and report.original_message_id != batch.batch_reference
    ):
        raise InvalidPain002Error(
            f"pain.002-filen gjelder meldingsreferanse «{report.original_message_id}», ikke "
            f"denne betalingsbunten («{batch.batch_reference}»)"
        )

    items_by_e2e = {item.end_to_end_id: item for item in batch.items}
    matched_any_tx = False
    for tx_sts in report.transactions:
        item = items_by_e2e.get(tx_sts.original_end_to_end_id)
        if item is None:
            continue
        matched_any_tx = True
        next_status = _item_status_from_code(tx_sts.status_code).value
        if item.status in _TERMINAL_ITEM_STATUSES and next_status not in _TERMINAL_ITEM_STATUSES:
            continue
        item.status = next_status
        item.bank_status_code = tx_sts.status_code[:16]
        reason_parts = [p for p in (tx_sts.reason_code, tx_sts.additional_info) if p]
        item.bank_status_reason = (": ".join(reason_parts))[:500] if reason_parts else None

    if not matched_any_tx and report.group_status is not None:
        # Group-level status report (no individual TxInfAndSts): apply uniformly,
        # without downgrading items that have already reached a terminal state.
        grp_item_status = _item_status_from_code(report.group_status).value
        for item in batch.items:
            if (
                item.status in _TERMINAL_ITEM_STATUSES
                and grp_item_status not in _TERMINAL_ITEM_STATUSES
            ):
                continue
            item.status = grp_item_status
            item.bank_status_code = report.group_status[:16]
            if report.group_reason:
                item.bank_status_reason = report.group_reason[:500]

    item_statuses = {item.status for item in batch.items}
    has_partial_settlement = (
        PaymentItemStatus.BETALT.value in item_statuses and len(item_statuses) > 1
    ) or (PaymentItemStatus.AVVIST.value in item_statuses and len(item_statuses) > 1)
    if item_statuses == {PaymentItemStatus.BETALT.value}:
        batch.status = PaymentBatchStatus.BETALT.value
    elif item_statuses == {PaymentItemStatus.AVVIST.value}:
        batch.status = PaymentBatchStatus.AVVIST.value
    elif has_partial_settlement:
        batch.status = PaymentBatchStatus.DELVIS_BETALT.value
    else:
        batch.status = PaymentBatchStatus.SENDT.value

    batch.pain002_status = (
        report.group_status[:16]
        if report.group_status
        else ("PART" if batch.status == PaymentBatchStatus.DELVIS_BETALT.value else "ACCP")
    )
    batch.pain002_received_at = utc_now()
    batch.pain002_reason = report.group_reason[:500] if report.group_reason else None
    await db.flush()
    return batch
