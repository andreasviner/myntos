"""MVA-spesifikasjon (VAT Report) grouped by SAF-T VAT code."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.errors import InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.statutory.common import ZERO, _to_decimal
from myntos.domain.mva.codes import DISPLAY_ORDER, MVA_CODES, CodeKind, Meldingskategori


@dataclass(frozen=True)
class VatSummaryRow:
    """One aggregated SAF-T VAT code row in the MVA specification."""

    standard_tax_code: str
    tax_code: str
    description: str
    #: ``utgaaende``, ``inngaaende``, or ``ikke_rapporterbar`` (codes 0, 7, 20-22).
    side: str
    is_reportable: bool
    rate: Decimal
    vat_specification: str | None
    #: Signed basis in øre (None on the deduction half of a reverse-charge code
    #: so total basis is never counted twice).
    basis: Decimal | None
    #: Signed VAT amount in øre: positive = payable output VAT, negative =
    #: deductible input VAT (matching Skatteetaten's MVA-melding sign convention).
    vat_amount: Decimal
    line_count: int


@dataclass(frozen=True)
class VatLineDetail:
    """One underlying posted voucher line carrying a VAT code."""

    gl_posting_date: date
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    account_number: str
    account_description: str
    description: str
    party_name: str | None
    tax_code: str
    standard_tax_code: str
    is_reportable: bool
    vat_specification: str | None
    rate: Decimal
    basis: Decimal
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal


@dataclass(frozen=True)
class VatReport:
    start_date: date
    end_date: date
    summary: tuple[VatSummaryRow, ...]
    lines: tuple[VatLineDetail, ...]
    total_output_vat: Decimal
    total_input_vat: Decimal
    net_vat: Decimal


@dataclass
class _VatBucket:
    description: str
    is_reportable: bool
    basis: Decimal = ZERO
    vat_amount: Decimal = ZERO
    line_count: int = 0


async def vat_report(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
) -> VatReport:
    """Compute MVA-spesifikasjon for ``[start_date, end_date]`` by ``gl_posting_date``.

    Uses ``gl_posting_date`` to match :mod:`myntos.domain.mva.service` so a
    report covering a VAT termin reconciles to the booked figures in the
    MVA-melding to the exact øre.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    raw_rows = (
        await db.execute(
            select(
                Transaction.gl_posting_date,
                Transaction.transaction_date,
                Transaction.id,
                Transaction.transaction_id,
                Journal.journal_id,
                Account.account_number,
                Account.description,
                Account.account_type,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.record_id,
                TransactionLine.id,
                Party.name,
                TaxCode.code,
                TaxCode.standard_tax_code,
                TaxCode.description,
                TaxCode.is_reportable,
                TransactionLine.tax_rate,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.tax_base,
                TransactionLine.debit_tax_amount,
                TransactionLine.credit_tax_amount,
                TransactionLine.vat_specification,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .outerjoin(
                Party,
                (Party.id == TransactionLine.party_id) & (Party.company_id == company.id),
            )
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                TaxCode.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start_date,
                Transaction.gl_posting_date <= end_date,
            )
            .order_by(
                Transaction.gl_posting_date,
                Transaction.transaction_date,
                Transaction.id,
                TransactionLine.id,
            )
        )
    ).all()

    # Key: (standard_code, internal_code, side, rate, vat_specification)
    buckets: dict[tuple[str, str, str, Decimal, str | None], _VatBucket] = {}
    details: list[VatLineDetail] = []
    total_output = ZERO
    total_input = ZERO
    reverse_charge_only = company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value

    for (
        gl_date,
        tx_date,
        tx_pk,
        voucher_no,
        journal_code,
        acc_number,
        acc_desc,
        acc_type,
        tx_desc,
        line_desc,
        _record_id,
        _line_pk,
        party_name,
        internal_code,
        standard_code,
        tax_desc,
        is_reportable,
        rate_raw,
        debit_raw,
        credit_raw,
        base_raw,
        debit_tax_raw,
        credit_tax_raw,
        vat_spec,
    ) in raw_rows:
        rate = rate_raw if isinstance(rate_raw, Decimal) else Decimal("0.000000")
        debit = _to_decimal(debit_raw)
        credit = _to_decimal(credit_raw)
        is_debit = debit > ZERO
        base_abs = (
            _to_decimal(base_raw) if base_raw is not None else (debit if is_debit else credit)
        )
        debit_tax = _to_decimal(debit_tax_raw)
        credit_tax = _to_decimal(credit_tax_raw)

        signed_base_credit_pos = -base_abs if is_debit else base_abs
        credit_tax_net = credit_tax - debit_tax
        known = MVA_CODES.get(str(standard_code)) if is_reportable else None

        if known is not None and known.kind is CodeKind.UTGAAENDE:
            line_basis = signed_base_credit_pos
            line_out = credit_tax_net
            line_in = ZERO
            b_key = (str(standard_code), str(internal_code), "utgaaende", rate, vat_spec)
            bucket = buckets.setdefault(b_key, _VatBucket(str(tax_desc), True))
            bucket.basis += line_basis
            bucket.vat_amount += line_out
            bucket.line_count += 1
        elif known is not None and known.kind is CodeKind.INNGAAENDE:
            line_basis = -signed_base_credit_pos
            line_out = ZERO
            line_in = -credit_tax_net
            b_key = (str(standard_code), str(internal_code), "inngaaende", rate, vat_spec)
            bucket = buckets.setdefault(b_key, _VatBucket(str(tax_desc), True))
            bucket.basis += line_basis
            bucket.vat_amount += credit_tax_net
            bucket.line_count += 1
        elif known is not None and known.kind is CodeKind.OMVENDT:
            # Buyer owes VAT on a purchase: debit basis is positive basis and
            # positive output VAT; when deductible (and not filing an
            # output-only omvendtAvgiftsplikt return under mval § 3-30), an
            # equal input deduction appears on its own summary row.
            deductible_omvendt = known.deductible and not reverse_charge_only
            line_basis = -signed_base_credit_pos
            line_out = -credit_tax_net
            line_in = -credit_tax_net if deductible_omvendt else ZERO
            out_key = (str(standard_code), str(internal_code), "utgaaende", rate, vat_spec)
            out_bucket = buckets.setdefault(out_key, _VatBucket(str(tax_desc), True))
            out_bucket.basis += line_basis
            out_bucket.vat_amount += line_out
            out_bucket.line_count += 1
            if deductible_omvendt:
                in_key = (str(standard_code), str(internal_code), "inngaaende", rate, vat_spec)
                in_bucket = buckets.setdefault(in_key, _VatBucket(str(tax_desc), True))
                in_bucket.vat_amount += credit_tax_net
                in_bucket.line_count += 1
        else:
            # Non-reportable code (0, 7, 20-22) or unknown custom code.
            line_basis = (
                signed_base_credit_pos
                if acc_type is AccountType.INNTEKT
                else -signed_base_credit_pos
            )
            line_out = ZERO
            line_in = ZERO
            nr_key = (str(standard_code), str(internal_code), "ikke_rapporterbar", rate, vat_spec)
            bucket = buckets.setdefault(nr_key, _VatBucket(str(tax_desc), False))
            bucket.basis += line_basis
            bucket.line_count += 1

        total_output += line_out
        total_input += line_in

        text = (line_desc or "").strip() or (tx_desc or "").strip()
        details.append(
            VatLineDetail(
                gl_posting_date=gl_date,
                transaction_date=tx_date,
                voucher_id=int(tx_pk),
                voucher_no=str(voucher_no),
                journal=str(journal_code),
                account_number=str(acc_number),
                account_description=str(acc_desc),
                description=text,
                party_name=str(party_name) if party_name is not None else None,
                tax_code=str(internal_code),
                standard_tax_code=str(standard_code),
                is_reportable=bool(is_reportable),
                vat_specification=str(vat_spec) if vat_spec is not None else None,
                rate=rate,
                basis=line_basis,
                output_vat=line_out,
                input_vat=line_in,
                net_vat=line_out - line_in,
            )
        )

    order = {code: idx for idx, code in enumerate(DISPLAY_ORDER)}
    side_order = {"utgaaende": 0, "inngaaende": 1, "ikke_rapporterbar": 2}
    summary_rows: list[VatSummaryRow] = []
    for (std_code, int_code, side, rate, vat_spec), bucket in buckets.items():
        known = MVA_CODES.get(std_code) if bucket.is_reportable else None
        # Hide basis on the input deduction mirror of a reverse-charge code so
        # total basis is not counted twice.
        show_basis = not (
            known is not None and known.kind is CodeKind.OMVENDT and side == "inngaaende"
        )
        summary_rows.append(
            VatSummaryRow(
                standard_tax_code=std_code,
                tax_code=int_code,
                description=bucket.description,
                side=side,
                is_reportable=bucket.is_reportable,
                rate=rate,
                vat_specification=vat_spec,
                basis=bucket.basis if show_basis else None,
                vat_amount=bucket.vat_amount,
                line_count=bucket.line_count,
            )
        )

    summary_rows.sort(
        key=lambda r: (
            not r.is_reportable,
            order.get(r.standard_tax_code, len(order)),
            r.standard_tax_code,
            side_order.get(r.side, 9),
            r.vat_specification is not None,
            r.vat_specification or "",
            -r.rate,
            r.tax_code,
        )
    )

    return VatReport(
        start_date=start_date,
        end_date=end_date,
        summary=tuple(summary_rows),
        lines=tuple(details),
        total_output_vat=total_output,
        total_input_vat=total_input,
        net_vat=total_output - total_input,
    )
