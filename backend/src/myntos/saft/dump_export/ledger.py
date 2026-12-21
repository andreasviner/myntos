"""Posted vouchers, bilag attachments, explanations, and per-year CSV reports for dumps."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.saft.dump_export.common import (
    _PARTY_TYPE_TO_PORTABLE,
    ZERO,
    _build_csv,
    _dec_str,
    _dimension_kind,
    _DumpWriter,
    _fmt_date_no,
    _fmt_nok_csv,
    _load_or_missing,
    _rate_str,
)
from myntos.storage.base import DocumentStorage


@dataclass(frozen=True)
class _LedgerExportResult:
    tx_key_by_pk: dict[int, str]
    vouchers_count: int
    total_lines: int
    attachments_exported: int
    fiscal_years: list[int]
    fy_by_year: dict[int, FinancialYear]


async def _export_vouchers_and_reports(
    db: AsyncSession,
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
    accounts: list[Account],
    accounts_json: list[dict[str, Any]],
    dim_types: list[DimensionType],
    party_key_by_id: dict[int, str],
) -> _LedgerExportResult:
    """Export all posted vouchers, bilag attachments/explanations, and per-year CSV reports."""
    tx_query = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .options(
            selectinload(Transaction.journal),
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
            selectinload(Transaction.lines)
            .selectinload(TransactionLine.analysis)
            .selectinload(TransactionLineAnalysis.dimension_value),
        )
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
        )
    )
    if year is not None:
        tx_query = tx_query.where(Transaction.financial_year == year)
    transactions = list(
        await db.scalars(
            tx_query.order_by(
                Transaction.financial_year,
                Transaction.gl_posting_date,
                Transaction.id,
            )
        )
    )

    dim_type_by_id: dict[int, DimensionType] = {dt.id: dt for dt in dim_types}

    # Load bilag attachments & explanations scoped to company_id
    att_rows = list(
        await db.scalars(
            select(Attachment)
            .where(Attachment.company_id == company.id, Attachment.removed_at.is_(None))
            .order_by(Attachment.transaction_pk, Attachment.id)
        )
    )
    atts_by_tx: dict[int, list[Attachment]] = {}
    for att in att_rows:
        atts_by_tx.setdefault(att.transaction_pk, []).append(att)

    expl_rows = list(
        await db.scalars(
            select(VoucherExplanation)
            .where(VoucherExplanation.company_id == company.id)
            .order_by(VoucherExplanation.transaction_pk, VoucherExplanation.id)
        )
    )
    expl_by_tx: dict[int, str] = {e.transaction_pk: e.text for e in expl_rows}

    reversed_pks: set[int] = {
        tx.reverses_transaction_pk for tx in transactions if tx.reverses_transaction_pk is not None
    }

    # Build unique voucher_key per transaction
    tx_key_by_pk: dict[int, str] = {}
    used_vkeys: set[str] = set()
    for tx in transactions:
        j_code = tx.journal.journal_id
        base_key = f"{j_code}-{tx.transaction_id}"
        candidate = base_key
        n = 2
        while candidate in used_vkeys:
            candidate = f"{base_key}-{n}"
            n += 1
        used_vkeys.add(candidate)
        tx_key_by_pk[tx.id] = candidate

    vouchers_json: list[dict[str, Any]] = []
    explanation_lines: list[str] = []
    total_lines = 0
    attachments_exported = 0
    vouchers_by_year: dict[int, list[Transaction]] = {}

    for tx in transactions:
        vouchers_by_year.setdefault(tx.financial_year, []).append(tx)
        vkey = tx_key_by_pk[tx.id]
        expl_text = expl_by_tx.get(tx.id)
        if expl_text:
            explanation_lines.append(
                f"[{tx.financial_year}] Bilag {tx.transaction_id} ({tx.journal.journal_id}):"
            )
            explanation_lines.append(expl_text.strip())
            explanation_lines.append("")

        att_list: list[dict[str, Any]] = []
        for seq, att in enumerate(atts_by_tx.get(tx.id, []), start=1):
            safe_voucher = sanitise_filename(vkey)
            safe_name = sanitise_filename(att.filename, content_type=att.content_type)
            target = f"bilag/{tx.financial_year}/{safe_voucher}_{seq:02d}_{safe_name}"
            content, missing_note = await _load_or_missing(
                storage,
                att.storage_key,
                label=f"bilag {vkey} (id {att.id})",
            )
            if content is not None:
                stored_arc = writer.add_bytes(target, content)
                attachments_exported += 1
                att_list.append(
                    {
                        "archive_path": stored_arc,
                        "filename": att.filename,
                        "content_type": att.content_type,
                        "byte_size": len(content),
                        "sha256": hashlib.sha256(content).hexdigest(),
                    }
                )
            elif missing_note is not None:
                writer.add_bytes(f"{target}.mangler.txt", missing_note.encode("utf-8"))
                writer.warnings.append(f"Mangler bilagsfil for {vkey} (id {att.id}).")

        lines_json: list[dict[str, Any]] = []
        sorted_lines = sorted(tx.lines, key=lambda item: (item.id, item.record_id))
        for line_no, ln in enumerate(sorted_lines, start=1):
            total_lines += 1
            dims: list[dict[str, str]] = []
            for anal in ln.analysis:
                dv = anal.dimension_value
                dim_t = dim_type_by_id.get(dv.dimension_type_id)
                dkind = _dimension_kind(dim_t.code, dim_t.description) if dim_t else "avdeling"
                dims.append(
                    {
                        "kind": dkind,
                        "code": dv.value,
                        "name": dv.description,
                    }
                )

            std_vat = ln.tax_code.standard_tax_code if ln.tax_code is not None else None
            vat_rate_pct: Decimal | None = (
                (ln.tax_rate * Decimal("100")).quantize(Decimal("0.01"))
                if ln.tax_rate is not None
                else None
            )
            vat_amt: Decimal | None = None
            if ln.debit_tax_amount and ln.debit_tax_amount > ZERO:
                vat_amt = ln.debit_tax_amount
            elif ln.credit_tax_amount and ln.credit_tax_amount > ZERO:
                vat_amt = ln.credit_tax_amount
            elif std_vat is not None:
                vat_amt = ZERO

            is_vat_line = ln.tax_code_id is None and ln.account.account_number.startswith(
                ("270", "271")
            )
            party_portable_type = (
                _PARTY_TYPE_TO_PORTABLE.get(ln.party.party_type, "customer")
                if ln.party is not None
                else None
            )
            lines_json.append(
                {
                    "line_number": line_no,
                    "account_number": ln.account.account_number,
                    "account_name": ln.account.description,
                    "party_key": party_key_by_id.get(ln.party_id) if ln.party_id else None,
                    "party_number": ln.party.party_id if ln.party else None,
                    "party_type": party_portable_type,
                    "party_name": ln.party.name if ln.party else None,
                    "description": ln.description,
                    "debit": _dec_str(ln.debit),
                    "credit": _dec_str(ln.credit),
                    "vat_code": std_vat,
                    "vat_rate": _rate_str(vat_rate_pct),
                    "vat_basis": _dec_str(ln.tax_base),
                    "vat_amount": _dec_str(vat_amt),
                    "vat_debit": _dec_str(ln.debit_tax_amount),
                    "vat_credit": _dec_str(ln.credit_tax_amount),
                    "vat_specification": ln.vat_specification,
                    "is_vat_line": is_vat_line,
                    "currency_code": ln.currency_code or "NOK",
                    "currency_amount": _dec_str(ln.currency_amount),
                    "exchange_rate": _rate_str(ln.exchange_rate),
                    "dimensions": dims,
                    "quantity": None,
                    "quantity_unit": None,
                }
            )

        vouchers_json.append(
            {
                "voucher_key": vkey,
                "fiscal_year": tx.financial_year,
                "voucher_number": tx.transaction_id,
                "journal_code": tx.journal.journal_id,
                "voucher_date": tx.transaction_date.isoformat(),
                "posting_date": tx.gl_posting_date.isoformat(),
                "description": tx.description,
                "reference": tx.source_document_id or "",
                "source_document_id": tx.source_document_id,
                "voucher_type": tx.voucher_type,
                "explanation": expl_text,
                "reverses_voucher_key": (
                    tx_key_by_pk.get(tx.reverses_transaction_pk)
                    if tx.reverses_transaction_pk
                    else None
                ),
                "is_reversed": tx.id in reversed_pks,
                "lines": lines_json,
                "attachments": att_list,
            }
        )

    writer.add_json("data/bilag.json", vouchers_json)
    if explanation_lines:
        heading = "Begrunnelser for manuelle bilag og korrigeringer (bokføringsforskriften § 5-12)"
        writer.add_bytes(
            "bilag/begrunnelser.txt",
            "\n".join([heading, "=" * len(heading), "", *explanation_lines]).encode("utf-8"),
        )

    # Financial years & per-year human-readable CSV reports
    fy_rows = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year)
        )
    )
    fy_by_year = {fy.year: fy for fy in fy_rows}
    years_set = set(vouchers_by_year.keys())
    if year is not None:
        years_set.add(year)
    elif not years_set and fy_rows:
        years_set.update(fy.year for fy in fy_rows)
    fiscal_years = sorted(years_set)

    # Opening balances per account per year for Saldobalanse CSV
    ob_by_year_acc: dict[tuple[int, str], Decimal] = {}
    for acc in accounts:
        for ob in acc.opening_balances:
            ob_by_year_acc[(ob.financial_year, acc.account_number)] = (
                ob.opening_debit - ob.opening_credit
            )

    for fy in fiscal_years:
        fy_txs = vouchers_by_year.get(fy, [])
        acc_totals: dict[str, list[Decimal]] = {}
        acc_meta: dict[str, tuple[str, str]] = {
            a["number"]: (a["name"], a["account_type"]) for a in accounts_json
        }
        for a in accounts_json:
            ib_val = ob_by_year_acc.get((fy, a["number"]), ZERO)
            if ib_val != ZERO:
                acc_totals[a["number"]] = [ib_val, ZERO, ZERO]

        journal_rows: list[list[Any]] = []
        hovedbok_rows: list[list[Any]] = []
        for tx in fy_txs:
            is_ib = tx.journal.journal_id == "IB"
            for ln in sorted(tx.lines, key=lambda item: (item.id, item.record_id)):
                anum = ln.account.account_number
                if anum not in acc_totals:
                    acc_totals[anum] = [ZERO, ZERO, ZERO]
                if is_ib:
                    if ob_by_year_acc.get((fy, anum), ZERO) == ZERO:
                        acc_totals[anum][0] += ln.debit - ln.credit
                else:
                    acc_totals[anum][1] += ln.debit
                    acc_totals[anum][2] += ln.credit
                vat_s = ln.tax_code.standard_tax_code if ln.tax_code else ""
                party_s = ln.party.name if ln.party else ""
                journal_rows.append(
                    [
                        tx.transaction_id,
                        _fmt_date_no(tx.gl_posting_date),
                        tx.journal.journal_id,
                        anum,
                        ln.account.description,
                        party_s,
                        vat_s,
                        ln.description or tx.description,
                        _fmt_nok_csv(ln.debit),
                        _fmt_nok_csv(ln.credit),
                    ]
                )
                hovedbok_rows.append(
                    [
                        anum,
                        ln.account.description,
                        _fmt_date_no(tx.gl_posting_date),
                        tx.transaction_id,
                        tx.journal.journal_id,
                        party_s,
                        vat_s,
                        ln.description or tx.description,
                        _fmt_nok_csv(ln.debit),
                        _fmt_nok_csv(ln.credit),
                    ]
                )

        sb_rows: list[list[Any]] = []
        for anum in sorted(acc_totals):
            ib_v, p_deb, p_cred = acc_totals[anum]
            ub_v = ib_v + p_deb - p_cred
            aname, atype = acc_meta.get(anum, (f"Konto {anum}", "expense"))
            sb_rows.append(
                [
                    anum,
                    aname,
                    atype,
                    _fmt_nok_csv(ib_v),
                    _fmt_nok_csv(p_deb),
                    _fmt_nok_csv(p_cred),
                    _fmt_nok_csv(ub_v),
                ]
            )
        writer.add_bytes(
            f"rapporter/{fy}/saldobalanse_{fy}.csv",
            _build_csv(
                [
                    "Konto",
                    "Kontonavn",
                    "Type",
                    "IB",
                    "Periode Debet",
                    "Periode Kredit",
                    "UB",
                ],
                sb_rows,
            ),
        )
        writer.add_bytes(
            f"rapporter/{fy}/bilagsjournal_{fy}.csv",
            _build_csv(
                [
                    "Bilagsnummer",
                    "Dato",
                    "Journal",
                    "Konto",
                    "Kontonavn",
                    "Part",
                    "MVA-kode",
                    "Beskrivelse",
                    "Debet",
                    "Kredit",
                ],
                journal_rows,
            ),
        )
        hovedbok_rows.sort(key=lambda r: (str(r[0]), str(r[3])))
        writer.add_bytes(
            f"rapporter/{fy}/hovedbok_{fy}.csv",
            _build_csv(
                [
                    "Konto",
                    "Kontonavn",
                    "Dato",
                    "Bilagsnummer",
                    "Journal",
                    "Part",
                    "MVA-kode",
                    "Beskrivelse",
                    "Debet",
                    "Kredit",
                ],
                hovedbok_rows,
            ),
        )

    return _LedgerExportResult(
        tx_key_by_pk=tx_key_by_pk,
        vouchers_count=len(vouchers_json),
        total_lines=total_lines,
        attachments_exported=attachments_exported,
        fiscal_years=fiscal_years,
        fy_by_year=fy_by_year,
    )
