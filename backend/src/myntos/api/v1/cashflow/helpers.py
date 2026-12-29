"""Shared serializers, label resolvers, and clock helpers for cashflow routes."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import CompanyContext
from myntos.core.clock import as_utc, utc_now
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment
from myntos.domain.firmakort.service import CARD_SETTLEMENT_VOUCHER_TYPE, CARD_TX_VOUCHER_TYPE
from myntos.domain.ledger import cashflow_import
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES
from myntos.domain.ledger.chart import (
    BAD_DEBT_VOUCHER_LABEL,
    BAD_DEBT_VOUCHER_TYPE,
    CREDIT_NOTE_REFUND_VOUCHER_LABEL,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    DIVIDEND_PAYOUT_VOUCHER_TYPE,
    FX_REVALUATION_VOUCHER_LABEL,
    FX_REVALUATION_VOUCHER_TYPE,
    IMPORT_VOUCHER_LABEL,
    IMPORT_VOUCHER_TYPE,
    INVOICE_PAYMENT_VOUCHER_LABEL,
    INVOICE_PAYMENT_VOUCHER_TYPE,
    LOAN_DRAWDOWN_VOUCHER_TYPE,
    LOAN_EXPANSION_VOUCHER_TYPE,
    LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE,
    LOAN_INSTALMENT_VOUCHER_TYPE,
    LOAN_INTEREST_VOUCHER_TYPE,
    MANUAL_VOUCHER_LABEL,
    MANUAL_VOUCHER_TYPE,
    NAV_REFUND_PAYOUT_VOUCHER_TYPE,
    PAYMENT_REALLOCATION_VOUCHER_LABEL,
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    PAYMENT_SETTLEMENT_VOUCHER_LABEL,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE,
    REISE_PAYOUT_VOUCHER_TYPE,
    REMINDER_VOUCHER_LABEL,
    REMINDER_VOUCHER_TYPE,
    SUPPLIER_PAYMENT_VOUCHER_LABEL,
    SUPPLIER_PAYMENT_VOUCHER_TYPE,
    SUPPLIER_PREPAYMENT_VOUCHER_TYPE,
    TAX_SETTLEMENT_VOUCHER_TYPE,
    VERDIPAPIR_BUY_VOUCHER_TYPE,
    VERDIPAPIR_DIVIDEND_VOUCHER_TYPE,
    VERDIPAPIR_SELL_VOUCHER_TYPE,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
    Z_REPORT_VOUCHER_LABEL,
    Z_REPORT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Account, Company, FinancialYear, Journal, Transaction
from myntos.domain.ledger.service import (
    COMPOSITE_LABEL,
    COMPOSITE_TYPE,
    CashFlowPart,
    CashFlowView,
    CompositePart,
)
from myntos.domain.skatt_ekstra.fiskeri import FISHING_VOUCHER_TYPE
from myntos.domain.skatt_ekstra.mva_ekstra import PROPORTIONAL_VOUCHER_TYPE
from myntos.domain.skatt_ekstra.toll.types import CUSTOMS_VOUCHER_TYPE
from myntos.domain.timer import project_dimension

from .schemas import (
    AttachmentResponse,
    CashFlowImportResponse,
    CashFlowImportRowResponse,
    CashFlowImportRowsRequest,
    CashFlowPartResponse,
    CashFlowResponse,
    CreateCompositeRequest,
    DuplicateDocumentMatchResponse,
    RemovedAttachmentResponse,
)

_OSLO = ZoneInfo("Europe/Oslo")


def _oslo_today() -> date:
    """Today in Norway, which is the day a VAT deadline is reckoned in."""
    return utc_now().astimezone(_OSLO).date()


async def _prelock_edit_financial_years(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    target_date: date,
    needed_accounts: Sequence[str] = (),
) -> None:
    """Pre-lock/pre-open distinct FinancialYear rows in ascending order before Journal FOR UPDATE.

    Cross-year corrections (covering both ``gl_posting_date`` and
    ``transaction_date`` on the original voucher) and edits that auto-seed an
    on-demand account (which acquires ``FinancialYear FOR SHARE`` on every open
    year inside ``kontoplan.create_account``) must lock all relevant
    ``FinancialYear`` rows in ascending order before ``reverse_cash_flow``
    acquires ``Journal FOR UPDATE``, preserving the canonical
    ``FinancialYear (asc) -> Journal`` lock order.
    """
    orig_row = (
        await db.execute(
            select(Transaction.gl_posting_date, Transaction.transaction_date)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id == voucher_pk, Journal.company_id == company.id)
        )
    ).one_or_none()
    if orig_row is None:
        return
    orig_gl_date, orig_tx_date = orig_row
    orig_years = {orig_gl_date.year, orig_tx_date.year}
    years: set[int] = set()
    if target_date.year not in orig_years or len(orig_years) > 1:
        years.update(orig_years)
        years.add(target_date.year)
    wanted = {num.strip() for num in needed_accounts if num and num.strip()}
    if wanted:
        existing_accounts = set(
            await db.scalars(
                select(Account.account_number).where(
                    Account.company_id == company.id,
                    Account.account_number.in_(wanted),
                )
            )
        )
        if wanted - existing_accounts:
            years.update(orig_years)
            years.add(target_date.year)
            years.update(
                await db.scalars(
                    select(FinancialYear.year).where(
                        FinancialYear.company_id == company.id,
                        FinancialYear.closed_at.is_(None),
                    )
                )
            )
    if not years:
        return
    for fy_year in sorted(years):
        locked = await db.scalar(
            select(FinancialYear.id)
            .where(
                FinancialYear.company_id == company.id,
                FinancialYear.year == fy_year,
            )
            .with_for_update(read=True)
        )
        if locked is None and fy_year == target_date.year:
            try:
                async with db.begin_nested():
                    await ledger_service.ensure_financial_year(db, company, fy_year, on=target_date)
            except LedgerError:
                pass


async def _composite_parts(
    db: AsyncSession,
    *,
    company: Company,
    payload: CreateCompositeRequest,
) -> list[CompositePart]:
    parts: list[CompositePart] = []
    for line in payload.lines:
        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=company,
            project_id=line.project_id,
            dimension_value_ids=line.dimension_value_ids,
        )
        parts.append(
            CompositePart(
                type_code=line.type_code,
                gross_amount=line.gross_amount,
                tax_code=line.tax_code,
                account_number=line.account_number,
                description=line.description,
                dimension_value_ids=tuple(dim_ids),
            )
        )
    return parts


_SPECIAL_VOUCHER_LABELS: dict[str, str] = {
    COMPOSITE_TYPE: COMPOSITE_LABEL,
    IMPORT_VOUCHER_TYPE: IMPORT_VOUCHER_LABEL,
    # A manual voucher on the bank account (a driftskreditt moved onto 1920)
    # counts in the year's money in and out, under its own name.
    MANUAL_VOUCHER_TYPE: MANUAL_VOUCHER_LABEL,
    INVOICE_PAYMENT_VOUCHER_TYPE: INVOICE_PAYMENT_VOUCHER_LABEL,
    SUPPLIER_PAYMENT_VOUCHER_TYPE: SUPPLIER_PAYMENT_VOUCHER_LABEL,
    SUPPLIER_PREPAYMENT_VOUCHER_TYPE: "Forskuddsbetaling til leverandør",
    REMINDER_VOUCHER_TYPE: REMINDER_VOUCHER_LABEL,
    BAD_DEBT_VOUCHER_TYPE: BAD_DEBT_VOUCHER_LABEL,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE: CREDIT_NOTE_REFUND_VOUCHER_LABEL,
    PAYMENT_REALLOCATION_VOUCHER_TYPE: PAYMENT_REALLOCATION_VOUCHER_LABEL,
    Z_REPORT_VOUCHER_TYPE: Z_REPORT_VOUCHER_LABEL,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE: PAYMENT_SETTLEMENT_VOUCHER_LABEL,
    FX_REVALUATION_VOUCHER_TYPE: FX_REVALUATION_VOUCHER_LABEL,
    TAX_SETTLEMENT_VOUCHER_TYPE: "Skatteoppgjør",
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE: "Kontooverføring",
    CARD_TX_VOUCHER_TYPE: "Firmakortkjøp",
    CARD_SETTLEMENT_VOUCHER_TYPE: "Firmakortoppgjør",
    REISE_PAYOUT_VOUCHER_TYPE: "Utbetaling av reiseregning og utlegg",
    NAV_REFUND_PAYOUT_VOUCHER_TYPE: "Utbetaling av NAV-refusjon",
    LOAN_DRAWDOWN_VOUCHER_TYPE: "Låneutbetaling",
    LOAN_EXPANSION_VOUCHER_TYPE: "Låneutvidelse",
    LOAN_INSTALMENT_VOUCHER_TYPE: "Terminbeløp på lån",
    LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE: "Ekstraordinært avdrag på lån",
    LOAN_INTEREST_VOUCHER_TYPE: "Renter på lån",
    DIVIDEND_PAYOUT_VOUCHER_TYPE: "Utbytteutbetaling",
    VERDIPAPIR_BUY_VOUCHER_TYPE: "Kjøp av verdipapir",
    VERDIPAPIR_SELL_VOUCHER_TYPE: "Salg av verdipapir",
    VERDIPAPIR_DIVIDEND_VOUCHER_TYPE: "Utbytte fra verdipapir",
    FISHING_VOUCHER_TYPE: "Fiskerioppgjør",
    PROPORTIONAL_VOUCHER_TYPE: "Forholdsmessig mva-fradrag",
    CUSTOMS_VOUCHER_TYPE: "Tolldeklarasjon",
    "lonnsutbetaling": "Lønnsutbetaling",
}


def _label_for(type_code: str | None) -> str | None:
    if type_code is None:
        return None
    special = _SPECIAL_VOUCHER_LABELS.get(type_code)
    if special is not None:
        return special
    entry_type = CASH_FLOW_TYPES.get(type_code)
    return entry_type.label if entry_type is not None else None


def _part_response(part: CashFlowPart) -> CashFlowPartResponse:
    return CashFlowPartResponse(
        type_code=part.type_code,
        type_label=_label_for(part.type_code),
        direction=part.direction,
        gross_amount=part.gross_amount,
        net_amount=part.net_amount,
        vat_amount=part.vat_amount,
        account_number=part.account_number,
        account_description=part.account_description,
        tax_code=part.tax_code,
        description=part.description,
        dimension_value_ids=list(part.dimension_value_ids),
    )


def _attachment_response(attachment: Attachment) -> AttachmentResponse:
    return AttachmentResponse(
        id=attachment.id,
        filename=attachment.filename,
        content_type=attachment.content_type,
        byte_size=attachment.byte_size,
        sha256=attachment.sha256,
    )


def _removed_attachment_response(
    attachment: Attachment, removed_by_name: str | None = None
) -> RemovedAttachmentResponse:
    if attachment.removed_at is None:
        raise ValueError("Cannot build RemovedAttachmentResponse for an active attachment")
    return RemovedAttachmentResponse(
        id=attachment.id,
        filename=attachment.filename,
        content_type=attachment.content_type,
        byte_size=attachment.byte_size,
        sha256=attachment.sha256,
        removed_at=as_utc(attachment.removed_at),
        removed_by_name=removed_by_name,
        removed_reason=attachment.removed_reason,
    )


def duplicate_match_response(
    match: bilag_service.DuplicateAttachmentMatch,
) -> DuplicateDocumentMatchResponse:
    return DuplicateDocumentMatchResponse(
        sha256=match.sha256,
        attachment_id=match.attachment_id,
        filename=match.filename,
        uploaded_at=as_utc(match.uploaded_at),
        voucher_id=match.voucher_id,
        voucher_no=match.voucher_no,
        financial_year=match.financial_year,
        occurred_on=match.occurred_on,
        description=match.description,
        journal_id=match.journal_id,
    )


def _cash_flow_response(
    view: CashFlowView,
    attachments: list[Attachment] | None = None,
    *,
    removed_attachments: list[Attachment] | None = None,
    removed_by_names: dict[int, str] | None = None,
    internal_note: str | None = None,
) -> CashFlowResponse:
    names = removed_by_names or {}
    return CashFlowResponse(
        id=view.id,
        voucher_no=view.voucher_no,
        occurred_on=view.occurred_on,
        direction=view.direction,
        type_code=view.type_code,
        type_label=_label_for(view.type_code),
        gross_amount=view.gross_amount,
        net_amount=view.net_amount,
        vat_amount=view.vat_amount,
        account_number=view.account_number,
        account_description=view.account_description,
        tax_code=view.tax_code,
        party_id=view.party_id,
        party_name=view.party_name,
        payment_account=view.payment_account,
        description=view.description,
        is_reversal=view.is_reversal,
        reversed_by_id=view.reversed_by_id,
        corrects_id=view.corrects_id,
        created_by_id=view.created_by_id,
        created_by_name=view.created_by_name,
        created_via=view.created_via,
        attachments=[_attachment_response(a) for a in attachments or []],
        removed_attachments=[
            _removed_attachment_response(
                a,
                names.get(a.removed_by_user_id) if a.removed_by_user_id is not None else None,
            )
            for a in removed_attachments or []
        ],
        parts=[_part_response(part) for part in view.parts],
        dimension_value_ids=list(view.dimension_value_ids),
        internal_note=internal_note,
    )


def _via(context: CompanyContext) -> str | None:
    """The name of the key this request was made with, for an entry it just posted."""
    return None if context.agent_key is None else context.agent_key.name


def _row_inputs(
    payload: CashFlowImportRowsRequest,
) -> list[cashflow_import.CashFlowImportRowInput]:
    return [
        cashflow_import.CashFlowImportRowInput(
            row_number=row.row_number,
            occurred_on=row.occurred_on,
            direction=row.direction,
            type_code=row.type_code,
            account_number=row.account_number,
            tax_code=row.tax_code,
            description=row.description,
            party_name=row.party_name,
            orgnr=row.orgnr,
            payment_method=row.payment_method,
            gross_amount=row.gross_amount,
            explicit_vat_amount=row.explicit_vat_amount,
        )
        for row in payload.rows
    ]


def _cashflow_import_response(
    company_id: int, result: cashflow_import.CashFlowImportResult
) -> CashFlowImportResponse:
    lang = current_language()
    return CashFlowImportResponse(
        company_id=company_id,
        dry_run=result.dry_run,
        total_rows=result.total_rows,
        valid_count=result.valid_count,
        booked_count=result.booked_count,
        error_count=result.error_count,
        duplicate_warning_count=result.duplicate_warning_count,
        high_vat_warning_count=result.high_vat_warning_count,
        missing_bilag_count=result.missing_bilag_count,
        total_in=result.total_in,
        total_out=result.total_out,
        net=result.net,
        total_vat=result.total_vat,
        total_reverse_charge_vat=result.total_reverse_charge_vat,
        reverse_charge_count=result.reverse_charge_count,
        total_credit_card=result.total_credit_card,
        rows=[
            CashFlowImportRowResponse(
                row_number=row.row_number,
                occurred_on=row.occurred_on,
                direction=row.direction,
                type_code=row.type_code,
                type_label=row.type_label,
                account_number=row.account_number,
                tax_code=row.tax_code,
                description=row.description,
                party_name=row.party_name,
                party_action=row.party_action,
                payment_method=row.payment_method,
                net_amount=row.net_amount,
                vat_amount=row.vat_amount,
                gross_amount=row.gross_amount,
                explicit_vat_amount=row.explicit_vat_amount,
                vat_free_amount=row.vat_free_amount,
                high_vat_warning=row.high_vat_warning,
                reverse_charge=row.reverse_charge,
                reverse_charge_deductible=row.reverse_charge_deductible,
                requires_bilag=row.requires_bilag,
                possible_duplicate=row.possible_duplicate,
                status=row.status,
                message=(
                    translate_error_detail("", row.message, language=lang)
                    if row.message is not None
                    else ""
                ),
                voucher_id=row.voucher_id,
                voucher_no=row.voucher_no,
            )
            for row in result.rows
        ],
    )
