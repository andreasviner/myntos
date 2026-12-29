"""Response serialization and form parsing helpers for bank API routes."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import ValidationError

from myntos.api.v1.bank.schemas import (
    BankRuleResponse,
    CsvColumnMappingPayload,
    IncomingEhfSuggestionResponse,
    IncomingMailSuggestionResponse,
    InternalTransferSuggestionResponse,
    InvoiceHintResponse,
    LinePsd2PaymentResponse,
    LineResponse,
    MatchedVoucherResponse,
    ReconciledTransferResponse,
    RefundHintResponse,
    RuleSuggestionResponse,
    SmartSuggestionResponse,
    StatementResponse,
    SubledgerSuggestionResponse,
    SuggestionResponse,
    SupplierInvoiceSuggestionResponse,
)
from myntos.domain.bank import csv_import, matching
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementLine
from myntos.domain.bank.payment_models import BankConnectedAccount, BankPaymentInstruction
from myntos.domain.bank.rules import RuleDirection, RuleSuggestion
from myntos.domain.bank.smart_suggestions import RefundPairHint, SmartSuggestion
from myntos.domain.bank.subledger_suggestions import SubledgerSuggestion
from myntos.domain.bank.transfers import InternalTransferSuggestion, ReconciledTransferInfo
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES
from myntos.domain.ledger.dimensions import InvalidDimensionError
from myntos.domain.ledger.models import Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.mottak.service import SenderTrust


def _statement_response(statement: BankStatement) -> StatementResponse:
    return StatementResponse(
        id=statement.id,
        company_id=statement.company_id,
        bank_account_id=statement.bank_account_id,
        account=statement.bank_account.account,
        account_label=statement.bank_account.label,
        statement_ref=statement.statement_ref,
        from_date=statement.from_date,
        to_date=statement.to_date,
        opening_balance=statement.opening_balance,
        closing_balance=statement.closing_balance,
        has_verified_balance=bank_service.has_known_balance(statement),
        lines_new=statement.lines_new,
        lines_known=statement.lines_known,
        filename=statement.file.filename,
        camt_version=statement.file.camt_version,
        sha256=statement.file.sha256,
        imported_at=statement.imported_at,
    )


def _suggestion_response(suggestion: matching.Suggestion) -> SuggestionResponse:
    candidate = suggestion.candidate
    entry_type = CASH_FLOW_TYPES.get(candidate.type_code) if candidate.type_code else None
    return SuggestionResponse(
        voucher_id=candidate.voucher_id,
        voucher_no=candidate.voucher_no,
        occurred_on=candidate.occurred_on,
        description=candidate.description,
        party_name=candidate.party_name,
        type_label=entry_type.label if entry_type is not None else None,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _supplier_suggestion_response(
    suggestion: matching.SupplierInvoiceSuggestion,
) -> SupplierInvoiceSuggestionResponse:
    c = suggestion.candidate
    return SupplierInvoiceSuggestionResponse(
        supplier_invoice_id=c.supplier_invoice_id,
        invoice_number=c.invoice_number,
        supplier_name=c.supplier_name,
        due_date=c.due_date,
        gross_amount=c.gross_amount,
        outstanding=c.outstanding,
        payment_reference=c.payment_reference,
        payment_state=SupplierPaymentState(c.payment_state),
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _subledger_suggestion_response(
    suggestion: SubledgerSuggestion,
) -> SubledgerSuggestionResponse:
    return SubledgerSuggestionResponse(
        party_id=suggestion.party_id,
        party_name=suggestion.party_name,
        account_number=suggestion.account_number,
        type_code=suggestion.type_code,
        open_balance=suggestion.open_balance,
        unlinked_open_balance=suggestion.unlinked_open_balance,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _ehf_suggestion_response(
    suggestion: matching.IncomingEhfSuggestion,
) -> IncomingEhfSuggestionResponse:
    c = suggestion.candidate
    doc_type: Literal["faktura", "kreditnota"] = (
        "kreditnota" if c.document_type == "kreditnota" else "faktura"
    )
    return IncomingEhfSuggestionResponse(
        incoming_id=c.incoming_id,
        document_type=doc_type,
        invoice_number=c.invoice_number,
        seller_name=c.seller_name,
        seller_orgnr=c.seller_orgnr,
        issue_date=c.issue_date,
        due_date=c.due_date,
        currency=c.currency,
        gross_amount=c.gross_amount,
        payment_reference=c.payment_reference,
        suggested_tax_code=c.suggested_tax_code,
        suggested_party_id=c.suggested_party_id,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _mail_suggestion_response(
    suggestion: matching.IncomingMailSuggestion,
) -> IncomingMailSuggestionResponse:
    c = suggestion.candidate
    source_kind: Literal["epost", "opplasting"] = (
        "opplasting" if c.source_kind == "opplasting" else "epost"
    )
    return IncomingMailSuggestionResponse(
        mail_id=c.mail_id,
        source_kind=source_kind,
        filename=c.filename,
        content_type=c.content_type,
        subject=c.subject,
        sender_name=c.sender_name,
        sender_email=c.sender_email,
        sender_trust=SenderTrust(c.sender_trust),
        security_warnings=list(c.security_warnings),
        received_at=c.received_at,
        hint_gross_amount=c.hint_gross_amount,
        hint_date=c.hint_date,
        hint_vendor=c.hint_vendor,
        hint_invoice_number=c.hint_invoice_number,
        hint_kid=c.hint_kid,
        hint_currency=c.hint_currency,
        hint_foreign_amount=c.hint_foreign_amount,
        suggested_type_code=c.hint_type_code,
        suggested_tax_code=c.hint_tax_code,
        suggested_description=c.hint_description,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _internal_transfer_suggestion_response(
    suggestion: InternalTransferSuggestion,
) -> InternalTransferSuggestionResponse:
    return InternalTransferSuggestionResponse(
        from_line_id=suggestion.from_line_id,
        to_line_id=suggestion.to_line_id,
        paired_line_id=suggestion.paired_line_id,
        from_bank_account_id=suggestion.from_bank_account_id,
        from_account=suggestion.from_account,
        from_account_label=suggestion.from_account_label,
        from_ledger_account=suggestion.from_ledger_account,
        to_bank_account_id=suggestion.to_bank_account_id,
        to_account=suggestion.to_account,
        to_account_label=suggestion.to_account_label,
        to_ledger_account=suggestion.to_ledger_account,
        same_ledger_account=suggestion.same_ledger_account,
        booking_date=suggestion.booking_date,
        paired_booking_date=suggestion.paired_booking_date,
        amount=suggestion.amount,
        score=suggestion.score,
        confidence="sterk" if suggestion.strong else "mulig",
        reasons=list(suggestion.reasons),
    )


def _reconciled_transfer_response(info: ReconciledTransferInfo) -> ReconciledTransferResponse:
    return ReconciledTransferResponse(
        paired_line_id=info.paired_line_id,
        other_bank_account_id=info.other_bank_account_id,
        other_account=info.other_account,
        other_account_label=info.other_account_label,
        other_ledger_account=info.other_ledger_account,
        same_ledger_account=info.same_ledger_account,
    )


def _smart_suggestion_response(suggestion: SmartSuggestion) -> SmartSuggestionResponse:
    return SmartSuggestionResponse(
        kind=suggestion.kind,
        type_code=suggestion.type_code,
        type_label=suggestion.type_label,
        tax_code=suggestion.tax_code,
        description=suggestion.description,
        reason=suggestion.reason,
        no_receipt_required=suggestion.no_receipt_required,
    )


def _refund_hint_response(hint: RefundPairHint) -> RefundHintResponse:
    return RefundHintResponse(
        paired_line_id=hint.paired_line_id,
        paired_booking_date=hint.paired_booking_date,
        paired_description=hint.paired_description,
        role=hint.role,
    )


def _rule_suggestion_response(suggestion: RuleSuggestion) -> RuleSuggestionResponse:
    return RuleSuggestionResponse(
        rule_id=suggestion.rule_id,
        rule_name=suggestion.rule_name,
        type_code=suggestion.type_code,
        type_label=suggestion.type_label,
        tax_code=suggestion.tax_code,
        party_id=suggestion.party_id,
        party_name=suggestion.party_name,
        dimension_value_ids=list(suggestion.dimension_value_ids),
        description=suggestion.description,
    )


def _rule_response(rule: BankRule) -> BankRuleResponse:
    entry_type = CASH_FLOW_TYPES.get(rule.type_code)
    party = rule.__dict__.get("party")
    return BankRuleResponse(
        id=rule.id,
        company_id=rule.company_id,
        name=rule.name,
        priority=rule.priority,
        direction=RuleDirection(rule.direction),
        match_text=rule.match_text,
        match_counterparty=rule.match_counterparty,
        min_amount=rule.min_amount,
        max_amount=rule.max_amount,
        type_code=rule.type_code,
        type_label=entry_type.label if entry_type is not None else None,
        tax_code=rule.tax_code,
        party_id=rule.party_id,
        party_name=party.name if party is not None else None,
        dimension_value_ids=[int(v) for v in (rule.dimension_value_ids or [])],
        description_template=rule.description_template,
        active=rule.active,
        created_at=rule.created_at,
    )


def _psd2_payment_response(instr: BankPaymentInstruction) -> LinePsd2PaymentResponse:
    supplier_invoice_id, payroll_run_id, mva_filing_id, _ = (
        bank_service.resolve_psd2_instruction_links(instr)
    )
    return LinePsd2PaymentResponse(
        instruction_id=instr.id,
        kind=instr.kind,
        status=instr.status,
        creditor_name=instr.creditor_name,
        amount=instr.amount,
        currency=instr.currency,
        cost_amount=instr.cost_amount,
        cost_currency=instr.cost_currency,
        exchange_rate=instr.exchange_rate,
        supplier_invoice_id=supplier_invoice_id,
        payroll_run_id=payroll_run_id,
        mva_filing_id=mva_filing_id,
        payment_batch_id=instr.payment_batch_id,
        settled_transaction_pk=instr.settled_transaction_pk,
        can_book=bank_service.psd2_instruction_can_book(instr),
    )


def _line_response(
    line: BankStatementLine,
    *,
    suggestions: list[matching.Suggestion] | None = None,
    reversed_vouchers: set[int] | None = None,
    invoices: dict[str, bank_service.InvoiceHint] | None = None,
    supplier_suggestions: list[matching.SupplierInvoiceSuggestion] | None = None,
    subledger_suggestions: list[SubledgerSuggestion] | None = None,
    ehf_suggestions: list[matching.IncomingEhfSuggestion] | None = None,
    mail_suggestions: list[matching.IncomingMailSuggestion] | None = None,
    rule_suggestion: RuleSuggestion | None = None,
    internal_transfer_suggestion: InternalTransferSuggestion | None = None,
    transfer_pair: ReconciledTransferInfo | None = None,
    smart_suggestion: SmartSuggestion | None = None,
    refund_hint: RefundPairHint | None = None,
    split_voucher: tuple[Transaction, int] | None = None,
    psd2_instructions: dict[str, BankPaymentInstruction] | None = None,
    connected_accounts: dict[int, BankConnectedAccount] | None = None,
) -> LineResponse:
    hint = (invoices or {}).get(line.kid) if line.kid else None
    rev_set = reversed_vouchers or set()
    matched_vouchers: list[MatchedVoucherResponse] = []
    resolved_voucher_id: int | None = line.transaction_pk
    resolved_voucher_no: str | None = (
        line.transaction.transaction_id if line.transaction is not None else None
    )
    split_line_count: int | None = None

    if line.transaction is not None:
        matched_vouchers.append(
            MatchedVoucherResponse(
                voucher_id=line.transaction.id,
                voucher_no=line.transaction.transaction_id,
                occurred_on=line.transaction.transaction_date,
                description=line.transaction.description,
                amount=line.amount,
                direction=line.direction,
                reversed=line.transaction.id in rev_set,
            )
        )
    elif line.voucher_matches:
        for link in line.voucher_matches:
            tx = link.transaction
            movement = bank_service.bank_movement(tx)
            tx_amount = abs(movement) if movement is not None else ZERO
            matched_vouchers.append(
                MatchedVoucherResponse(
                    voucher_id=tx.id,
                    voucher_no=tx.transaction_id,
                    occurred_on=tx.transaction_date,
                    description=tx.description,
                    amount=tx_amount,
                    direction=line.direction,
                    reversed=tx.id in rev_set,
                )
            )
    elif split_voucher is not None:
        split_tx, sibling_count = split_voucher
        resolved_voucher_id = split_tx.id
        resolved_voucher_no = split_tx.transaction_id
        split_line_count = sibling_count
        matched_vouchers.append(
            MatchedVoucherResponse(
                voucher_id=split_tx.id,
                voucher_no=split_tx.transaction_id,
                occurred_on=split_tx.transaction_date,
                description=split_tx.description,
                amount=line.amount,
                direction=line.direction,
                reversed=split_tx.id in rev_set,
            )
        )
    elif transfer_pair is not None and transfer_pair.voucher is not None:
        tx = transfer_pair.voucher
        resolved_voucher_id = tx.id
        resolved_voucher_no = tx.transaction_id
        matched_vouchers.append(
            MatchedVoucherResponse(
                voucher_id=tx.id,
                voucher_no=tx.transaction_id,
                occurred_on=tx.transaction_date,
                description=tx.description,
                amount=line.amount,
                direction=line.direction,
                reversed=tx.id in rev_set,
            )
        )

    any_reversed = (resolved_voucher_id is not None and resolved_voucher_id in rev_set) or any(
        link.transaction_pk in rev_set for link in line.voucher_matches
    )
    e2e = bank_service.normalize_end_to_end_id(line.end_to_end_id)
    psd2_instr = (
        psd2_instructions.get(e2e) if (psd2_instructions is not None and e2e is not None) else None
    )
    conn_acct = (
        connected_accounts.get(line.bank_account_id)
        if (connected_accounts is not None and (line.bank_reference or "").strip())
        else None
    )
    return LineResponse(
        id=line.id,
        company_id=line.company_id,
        statement_id=line.statement_id,
        bank_account_id=line.bank_account_id,
        booking_date=line.booking_date,
        value_date=line.value_date,
        amount=line.amount,
        direction=line.direction,
        counterparty_name=line.counterparty_name,
        remittance=line.remittance,
        kid=line.kid,
        bank_reference=line.bank_reference,
        additional_info=line.additional_info,
        voucher_id=resolved_voucher_id,
        voucher_no=resolved_voucher_no,
        match_kind=line.match_kind,
        matched_at=line.matched_at,
        voucher_reversed=any_reversed,
        matched_vouchers=matched_vouchers,
        suggestions=[_suggestion_response(s) for s in suggestions or []],
        invoice=(
            InvoiceHintResponse(
                document_id=hint.document_id,
                document_number=hint.document_number,
                buyer_name=hint.buyer_name,
                outstanding=hint.outstanding,
                payment_state=hint.state,
            )
            if hint is not None
            else None
        ),
        supplier_invoice_suggestions=[
            _supplier_suggestion_response(s) for s in supplier_suggestions or []
        ],
        subledger_suggestions=[
            _subledger_suggestion_response(s) for s in subledger_suggestions or []
        ],
        incoming_ehf_suggestions=[_ehf_suggestion_response(s) for s in ehf_suggestions or []],
        incoming_mail_suggestions=[_mail_suggestion_response(s) for s in mail_suggestions or []],
        rule_suggestion=(
            _rule_suggestion_response(rule_suggestion) if rule_suggestion is not None else None
        ),
        internal_transfer_suggestion=(
            _internal_transfer_suggestion_response(internal_transfer_suggestion)
            if internal_transfer_suggestion is not None
            else None
        ),
        transfer_pair=(
            _reconciled_transfer_response(transfer_pair) if transfer_pair is not None else None
        ),
        smart_suggestion=(
            _smart_suggestion_response(smart_suggestion) if smart_suggestion is not None else None
        ),
        refund_hint=_refund_hint_response(refund_hint) if refund_hint is not None else None,
        split_line_count=split_line_count,
        psd2_payment=_psd2_payment_response(psd2_instr) if psd2_instr is not None else None,
        connected_account_id=conn_acct.id if conn_acct is not None else None,
    )


def _parse_csv_mapping_json(raw: str | None) -> csv_import.CsvColumnMapping | None:
    """Decode optional ``mapping_json`` form field into a validated column mapping."""
    if raw is None or not raw.strip():
        return None
    try:
        loaded = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        raise InvalidBankStatementError("ugyldig JSON i kolonneoppsettet (mapping_json)") from error
    if not isinstance(loaded, dict):
        raise InvalidBankStatementError("kolonneoppsettet (mapping_json) må være et JSON-objekt")
    try:
        parsed = CsvColumnMappingPayload.model_validate(loaded)
    except ValidationError as error:
        raise InvalidBankStatementError(
            "ugyldige felt i kolonneoppsettet (mapping_json)"
        ) from error
    return csv_import.CsvColumnMapping(
        date_column=parsed.date_column,
        value_date_column=parsed.value_date_column,
        amount_column=parsed.amount_column,
        in_column=parsed.in_column,
        out_column=parsed.out_column,
        description_column=parsed.description_column,
        counterparty_column=parsed.counterparty_column,
        kid_column=parsed.kid_column,
        reference_column=parsed.reference_column,
        balance_column=parsed.balance_column,
        currency_column=parsed.currency_column,
        type_column=parsed.type_column,
        status_column=parsed.status_column,
        delimiter=parsed.delimiter,
        invert_amount_sign=parsed.invert_amount_sign,
        skip_rows=parsed.skip_rows,
    )


def _mapping_response(mapping: csv_import.CsvColumnMapping) -> CsvColumnMappingPayload:
    return CsvColumnMappingPayload(
        date_column=mapping.date_column,
        value_date_column=mapping.value_date_column,
        amount_column=mapping.amount_column,
        in_column=mapping.in_column,
        out_column=mapping.out_column,
        description_column=mapping.description_column,
        counterparty_column=mapping.counterparty_column,
        kid_column=mapping.kid_column,
        reference_column=mapping.reference_column,
        balance_column=mapping.balance_column,
        currency_column=mapping.currency_column,
        type_column=mapping.type_column,
        status_column=mapping.status_column,
        delimiter=mapping.delimiter,
        invert_amount_sign=mapping.invert_amount_sign,
        skip_rows=mapping.skip_rows,
    )


def _parse_dimension_ids_form(raw: str | None) -> list[int]:
    if raw is None or not raw.strip():
        return []
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            loaded = json.loads(stripped)
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            raise InvalidDimensionError("ugyldig JSON i dimension_value_ids") from error
        if not isinstance(loaded, list):
            raise InvalidDimensionError("dimension_value_ids må være en liste med heltall")
        parsed: list[int] = []
        for item in loaded:
            if isinstance(item, bool) or not isinstance(item, int):
                raise InvalidDimensionError("dimension_value_ids må inneholde heltall")
            parsed.append(item)
        if len(parsed) > 9:
            raise InvalidDimensionError("du kan velge høyst ni dimensjonsverdier")
        return parsed
    parts = [part.strip() for part in stripped.split(",") if part.strip()]
    if len(parts) > 9:
        raise InvalidDimensionError("du kan velge høyst ni dimensjonsverdier")
    out: list[int] = []
    for part in parts:
        if not (part.isascii() and part.isdigit()):
            raise InvalidDimensionError("dimension_value_ids må inneholde heltall")
        out.append(int(part))
    return out
