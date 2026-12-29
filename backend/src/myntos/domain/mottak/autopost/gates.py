"""Deterministic bookkeeping safety gates for automatic invoice posting."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos import ext
from myntos.core.formatting import format_decimal
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.ledger import kontoplan, period_locks, posting, vatstatus
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    PAYABLES_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import InvalidOrgnrError, PeriodLockedError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    DimensionValue,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost_models import (
    AutopostCodingSource,
    AutopostSettings,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.mottak.models import CompanyInboxAddress, IncomingMailDocument
from myntos.domain.mottak.trust import SenderTrust
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.domain.parter import warnings as parter_warnings

from .parsing import _tax_code_rate_percent
from .rules import _rule_matches, match_coding_rules
from .types import (
    _ROUNDING_TOLERANCE_NOK,
    AutopostDisabledError,
    CodedLineProposal,
    IncomingEvaluation,
    IncomingLineForCoding,
    _clean_orgnr_for_match,
    _kr,
)

_NAME_TOKEN_RE = re.compile(r"[a-z0-9æøå]+")
_LEGAL_SUFFIX_TOKENS = frozenset(
    {"as", "asa", "enk", "ans", "da", "nuf", "sa", "ba", "ks", "sti", "fl", "org"}
)


def _name_tokens(value: str) -> set[str]:
    return {
        tok
        for tok in _NAME_TOKEN_RE.findall(value.casefold())
        if len(tok) >= 2 and tok not in _LEGAL_SUFFIX_TOKENS
    }


def _mail_buyer_mismatch_reason(
    company: Company,
    reading: ext.MailPdfReading,
    extracted_text: str,
    *,
    is_en: bool,
) -> str | None:
    """Detect invoices addressed to a private person or a different organisation."""
    own_orgnr = _clean_orgnr_for_match(company.orgnr)
    reading_orgnrs = {
        cleaned for raw in (reading.orgnrs or ()) if (cleaned := _clean_orgnr_for_match(raw))
    }
    buyer_orgnr = _clean_orgnr_for_match(reading.buyer_orgnr)

    if reading.buyer_mismatch:
        return (
            "Invoice recipient does not match this company: held for manual review"
            if is_en
            else "Fakturamottakeren ser ikke ut til å stemme med dette selskapet: "
            "holdt tilbake for manuell kontroll"
        )

    if buyer_orgnr is not None:
        if own_orgnr is None or buyer_orgnr != own_orgnr:
            return (
                f"Invoice is addressed to another organisation number ({buyer_orgnr}): "
                "held for manual review"
                if is_en
                else f"Fakturaen er adressert til et annet organisasjonsnummer ({buyer_orgnr}): "
                "holdt tilbake for manuell kontroll"
            )
        return None

    # If the company's own org.nr. appears on the document, buyer identity matches.
    if own_orgnr is not None:
        if own_orgnr in reading_orgnrs:
            return None
        orgnr_pattern = r"(?<!\d)" + r"[\s.]?".join(own_orgnr) + r"(?!\d)"
        if extracted_text and re.search(orgnr_pattern, extracted_text):
            return None

    buyer_name = (reading.buyer_name or "").strip()
    if not buyer_name:
        return None

    company_tokens = _name_tokens(company.name or "")
    buyer_tokens = _name_tokens(buyer_name)
    if company_tokens and buyer_tokens and (company_tokens & buyer_tokens):
        return None

    # Guard against a misread seller name sitting in buyer_name.
    seller_tokens = _name_tokens(reading.seller_name or "")
    if seller_tokens and buyer_tokens and (seller_tokens & buyer_tokens):
        return None

    # If the company's own name appears verbatim in the PDF text, do not flag a
    # secondary contact/attention line.
    norm_company = " ".join(sorted(company_tokens))
    if (
        extracted_text.strip()
        and norm_company
        and company.name
        and company.name.strip().casefold() in extracted_text.casefold()
    ):
        return None

    return (
        f"Invoice is addressed to {buyer_name} rather than {company.name}: "
        "held for manual review (check whether private outlay)"
        if is_en
        else f"Fakturaen er adressert til {buyer_name} og ikke {company.name}: "
        "holdt tilbake for manuell kontroll (kontroller om kjøpet er privat utlegg)"
    )


def _check_vat_consistency_reasons(
    *,
    final_lines: Sequence[CodedLineProposal],
    raw_lines: Sequence[IncomingLineForCoding],
    distinct_codings: set[tuple[str | None, str | None, int | None]],
    valid_tax_codes: dict[str, TaxCode],
    invoice_date: date | None,
    amount_nok: Decimal,
    verify_printed_vat: bool,
    doc_vat_amount: Decimal | None,
    has_multiple_tax_subtotals: bool = False,
    lines_match_total: bool = True,
    is_en: bool,
) -> list[str]:
    """Verify rule/KI VAT codes against printed VAT rates, amounts, and reverse-charge rules."""
    reasons: list[str] = []
    for ln, raw_ln in zip(final_lines, raw_lines, strict=True):
        if ln.tax_code is None or (tc := valid_tax_codes.get(ln.tax_code)) is None:
            continue
        tc_kind = kind_of(tc.standard_tax_code)
        if tc_kind is CodeKind.INNGAAENDE:
            tc_pct = _tax_code_rate_percent(tc, invoice_date)
            if tc_pct is not None and tc_pct > ZERO:
                if raw_ln.vat_percent is not None and abs(tc_pct - raw_ln.vat_percent) > Decimal(
                    "0.05"
                ):
                    inv_pct = format_decimal(raw_ln.vat_percent, decimal_sep="." if is_en else ",")
                    code_pct = format_decimal(tc_pct, decimal_sep="." if is_en else ",")
                    reasons.append(
                        f"Invoice VAT rate ({inv_pct}%) differs from VAT code {ln.tax_code} "
                        f"({code_pct}%): held for manual review"
                        if is_en
                        else f"Mva-satsen på fakturaen ({inv_pct} %) avviker fra mva-kode "
                        f"{ln.tax_code} ({code_pct} %): holdt tilbake for manuell kontroll"
                    )
                elif verify_printed_vat and ln.gross_amount > ZERO:
                    _, calc_vat = posting.split_gross(ln.gross_amount, tc_pct / Decimal("100"))
                    if abs(calc_vat - ln.vat_amount) > _ROUNDING_TOLERANCE_NOK or (
                        ln.vat_amount == ZERO and calc_vat > ZERO
                    ):
                        reasons.append(
                            f"Printed VAT ({_kr(ln.vat_amount)} NOK) deviates from VAT "
                            f"calculated for code {ln.tax_code} ({_kr(calc_vat)} NOK): "
                            "held for manual review"
                            if is_en
                            else f"Mva-beløpet på fakturaen ({_kr(ln.vat_amount)} kr) avviker "
                            f"fra beregnet mva for mva-kode {ln.tax_code} "
                            f"({_kr(calc_vat)} kr): holdt tilbake for manuell kontroll"
                        )
                elif not verify_printed_vat:
                    reasons.append(
                        f"Printed VAT could not be verified on the invoice for VAT code "
                        f"{ln.tax_code}: held for manual review (VAT Act section 8-1)"
                        if is_en
                        else f"Mva på fakturaen kunne ikke bekreftes for mva-kode {ln.tax_code}: "
                        "holdt tilbake for manuell kontroll (merverdiavgiftsloven § 8-1)"
                    )
        elif tc_kind is CodeKind.OMVENDT:
            if (
                (raw_ln.vat_percent is not None and raw_ln.vat_percent > ZERO)
                or (verify_printed_vat and ln.vat_amount > ZERO)
                or (verify_printed_vat and doc_vat_amount is not None and doc_vat_amount > ZERO)
            ):
                reasons.append(
                    f"Invoice already includes printed VAT and cannot be auto-posted with "
                    f"reverse-charge code {ln.tax_code}: held for manual review"
                    if is_en
                    else f"Fakturaen inneholder allerede mva og kan ikke autobokføres med "
                    f"omvendt avgiftsplikt (mva-kode {ln.tax_code}): "
                    "holdt tilbake for manuell kontroll"
                )
            elif not verify_printed_vat:
                reasons.append(
                    f"Printed VAT could not be verified on the invoice for reverse-charge "
                    f"VAT code {ln.tax_code}: held for manual review"
                    if is_en
                    else f"Mva på fakturaen kunne ikke bekreftes for omvendt avgiftsplikt "
                    f"(mva-kode {ln.tax_code}): holdt tilbake for manuell kontroll"
                )

    # When single-coding collapses to ``amount_nok`` on posting, verify document-level
    # printed VAT too so VAT-free document charges or mixed-rate negative lines
    # never cause input VAT over-deduction.
    if (
        verify_printed_vat
        and doc_vat_amount is not None
        and amount_nok > ZERO
        and len(distinct_codings) == 1
        and final_lines
        and final_lines[0].tax_code is not None
        and (doc_tc := valid_tax_codes.get(final_lines[0].tax_code)) is not None
        and kind_of(doc_tc.standard_tax_code) is CodeKind.INNGAAENDE
    ):
        doc_tc_pct = _tax_code_rate_percent(doc_tc, invoice_date)
        if doc_tc_pct is not None and doc_tc_pct > ZERO:
            _, doc_calc_vat = posting.split_gross(amount_nok, doc_tc_pct / Decimal("100"))
            if abs(doc_calc_vat - doc_vat_amount) > _ROUNDING_TOLERANCE_NOK or (
                doc_vat_amount == ZERO and doc_calc_vat > ZERO
            ):
                reasons.append(
                    f"Total printed VAT ({_kr(doc_vat_amount)} NOK) deviates from VAT calculated "
                    f"on the invoice total for code {final_lines[0].tax_code} "
                    f"({_kr(doc_calc_vat)} NOK): held for manual review"
                    if is_en
                    else f"Samlet mva-beløp på fakturaen ({_kr(doc_vat_amount)} kr) avviker fra "
                    f"beregnet mva på fakturatotalen for mva-kode {final_lines[0].tax_code} "
                    f"({_kr(doc_calc_vat)} kr): holdt tilbake for manuell kontroll"
                )
    elif (
        verify_printed_vat
        and doc_vat_amount is not None
        and amount_nok > ZERO
        and len(distinct_codings) > 1
        and final_lines
    ):
        # For multi-line split coding (len(distinct_codings) > 1), verify that
        # aggregate claimed input VAT across all lines never exceeds the invoice's
        # printed TaxTotal (merverdiavgiftsloven § 8-1), and matches when every
        # line claims input VAT (still permitting intentional code-0 non-deduction
        # on specific lines where claimed VAT <= printed VAT).
        claimed_input_vat = ZERO
        all_inngaaende = True
        for ln in final_lines:
            tc = valid_tax_codes.get(ln.tax_code) if ln.tax_code is not None else None
            if tc is None or kind_of(tc.standard_tax_code) is not CodeKind.INNGAAENDE:
                all_inngaaende = False
                continue
            tc_pct = _tax_code_rate_percent(tc, invoice_date)
            if tc_pct is not None and tc_pct > ZERO and ln.gross_amount > ZERO:
                _, line_calc_vat = posting.split_gross(ln.gross_amount, tc_pct / Decimal("100"))
                claimed_input_vat += line_calc_vat
        if claimed_input_vat > ZERO and (
            claimed_input_vat > doc_vat_amount + _ROUNDING_TOLERANCE_NOK
            or (doc_vat_amount == ZERO and claimed_input_vat > ZERO)
            or (
                all_inngaaende and abs(claimed_input_vat - doc_vat_amount) > _ROUNDING_TOLERANCE_NOK
            )
        ):
            reasons.append(
                f"Total printed VAT ({_kr(doc_vat_amount)} NOK) deviates from VAT calculated "
                f"across the invoice lines ({_kr(claimed_input_vat)} NOK): "
                "held for manual review"
                if is_en
                else f"Samlet mva-beløp på fakturaen ({_kr(doc_vat_amount)} kr) avviker fra "
                f"beregnet inngående mva på fakturalinjene ({_kr(claimed_input_vat)} kr): "
                "holdt tilbake for manuell kontroll"
            )
    if has_multiple_tax_subtotals:
        distinct_tax_codes = {ln.tax_code for ln in final_lines if ln.tax_code is not None}
        claims_vat_reporting = any(
            ln.tax_code is not None
            and (tc := valid_tax_codes.get(ln.tax_code)) is not None
            and kind_of(tc.standard_tax_code) in (CodeKind.INNGAAENDE, CodeKind.OMVENDT)
            for ln in final_lines
        )
        missing_line_rate = any(raw_ln.vat_percent is None for raw_ln in raw_lines)
        if claims_vat_reporting and (
            not lines_match_total or len(distinct_tax_codes) <= 1 or missing_line_rate
        ):
            reasons.append(
                "EHF invoice contains multiple VAT rates and cannot be auto-posted under a "
                "single VAT code or without complete line-level rates: held for manual review"
                if is_en
                else "EHF-fakturaen har flere mva-satser og kan ikke autobokføres med én "
                "mva-kode eller uten fullstendig linjefordeling: holdt tilbake for manuell "
                "kontroll"
            )
    return reasons


async def _find_duplicate_reason(
    db: AsyncSession,
    *,
    company: Company,
    supplier_orgnr: str | None,
    supplier_name: str,
    invoice_number: str | None,
    invoice_date: date | None,
    amount_nok: Decimal,
) -> str | None:
    """Detect already-booked duplicate supplier invoices (non-reversed AP & cashflow vouchers)."""
    is_en = current_language() == "en"
    norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
    norm_name = supplier_name.strip().casefold()
    norm_num = (invoice_number or "").strip().casefold()

    def _same_supplier(party: Party) -> bool:
        if norm_orgnr and party.orgnr and _clean_orgnr_for_match(party.orgnr) == norm_orgnr:
            return True
        return bool(norm_name and party.name.strip().casefold() == norm_name)

    inv_rows = (
        await db.execute(
            select(SupplierInvoice, Party)
            .join(Party, Party.id == SupplierInvoice.party_id)
            .where(SupplierInvoice.company_id == company.id)
        )
    ).all()
    if inv_rows:
        tx_pks = [inv.transaction_pk for inv, _ in inv_rows]
        reversed_pks = set(
            await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.reverses_transaction_pk.in_(tx_pks),
                )
            )
        )
        for inv, party in inv_rows:
            if inv.transaction_pk in reversed_pks:
                continue
            if not _same_supplier(party):
                continue
            if norm_num and inv.invoice_number.strip().casefold() == norm_num:
                if is_en:
                    return (
                        f"Possible duplicate: supplier invoice {inv.invoice_number} "
                        f"from {party.name} is already booked"
                    )
                return (
                    f"Mulig duplikat: leverandørfaktura med fakturanummer {inv.invoice_number} "
                    f"fra {party.name} er allerede bokført"
                )
            inv_nok = leverandor_service.effective_nok_gross(inv)
            if (
                invoice_date is not None
                and inv.invoice_date == invoice_date
                and inv_nok == amount_nok
            ):
                if is_en:
                    return (
                        f"Possible duplicate: invoice for {_kr(amount_nok)} NOK dated "
                        f"{invoice_date.isoformat()} from {party.name} is already booked"
                    )
                return (
                    f"Mulig duplikat: faktura på {_kr(amount_nok)} kr datert "
                    f"{invoice_date.isoformat()} fra {party.name} er allerede bokført"
                )

    # Also catch duplicates booked directly in cash-flow (same supplier + date + amount).
    if invoice_date is not None:
        matching_tx_rows = (
            await db.execute(
                select(Transaction, Party, Journal.journal_id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .join(Party, Party.id == TransactionLine.party_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.is_(None),
                    Transaction.transaction_date == invoice_date,
                    Party.company_id == company.id,
                    Party.party_type == PartyType.LEVERANDOR,
                )
                .distinct()
            )
        ).all()
        if matching_tx_rows:
            cand_pks = [tx.id for tx, _, _ in matching_tx_rows]
            rev_cand = set(
                await db.scalars(
                    select(Transaction.reverses_transaction_pk)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company.id,
                        Transaction.reverses_transaction_pk.in_(cand_pks),
                    )
                )
            )
            settlement_accounts = frozenset(
                {BANK_ACCOUNT, CASH_ACCOUNT, CREDIT_CARD_ACCOUNT, PAYABLES_ACCOUNT}
            )
            for tx, party, journal_code in matching_tx_rows:
                if tx.id in rev_cand or not _same_supplier(party):
                    continue
                tx_ref = (
                    f"{journal_code} {tx.transaction_id}" if journal_code else tx.transaction_id
                )
                if (
                    norm_num
                    and tx.source_document_id
                    and tx.source_document_id.strip().casefold() == norm_num
                ):
                    if is_en:
                        return (
                            f"Possible duplicate: voucher {tx_ref} with document "
                            f"number {tx.source_document_id} from {party.name} is already booked"
                        )
                    return (
                        f"Mulig duplikat: bilag {tx_ref} med dokumentnummer "
                        f"{tx.source_document_id} fra {party.name} er allerede bokført"
                    )
                tx_line_rows = (
                    await db.execute(
                        select(
                            Account.account_number,
                            TransactionLine.debit,
                            TransactionLine.credit,
                        )
                        .join(Account, Account.id == TransactionLine.account_id)
                        .where(TransactionLine.transaction_pk == tx.id)
                    )
                ).all()
                # Use the actual payment/payable settlement line (1920/1900/2385/2400
                # or sub-bank 192x) so reverse-charge VAT postings (Dr 2710 / Cr 2700)
                # do not inflate a 1 000 kr invoice into 1 250 kr.
                settlement_lines = [
                    (debit or ZERO, credit or ZERO)
                    for acct_no, debit, credit in tx_line_rows
                    if acct_no in settlement_accounts or acct_no.startswith("192")
                ]
                if settlement_lines:
                    tx_total = quantize_money(
                        abs(sum((credit - debit for debit, credit in settlement_lines), ZERO))
                    )
                else:
                    tx_total = quantize_money(
                        sum((debit or ZERO for _, debit, _ in tx_line_rows), ZERO)
                    )
                if tx_total == amount_nok:
                    if is_en:
                        return (
                            f"Possible duplicate: voucher {tx_ref} for "
                            f"{_kr(amount_nok)} NOK dated {invoice_date.isoformat()} from "
                            f"{party.name} is already booked"
                        )
                    return (
                        f"Mulig duplikat: bilag {tx_ref} på {_kr(amount_nok)} kr "
                        f"datert {invoice_date.isoformat()} fra {party.name} er allerede bokført"
                    )

    return None


async def _check_period_open_reason(db: AsyncSession, *, company: Company, on: date) -> str | None:
    is_en = current_language() == "en"
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if fy is not None and fy.closed_at is not None:
        if is_en:
            return f"Financial year {on.year} is closed and locked for new postings"
        return f"Regnskapsåret {on.year} er avsluttet og stengt for nye føringer"
    try:
        await period_locks.require_period_open(db, company=company, on=on)
    except PeriodLockedError:
        if is_en:
            return (
                f"Period {on.year:04d}-{on.month:02d} is locked under Period lock and cannot "
                "be posted automatically"
            )
        return (
            f"Perioden {on.year:04d}-{on.month:02d} er låst under Periodelås og kan ikke "
            "bokføres automatisk"
        )
    return None


def _ehf_totals_mismatch_reason(
    *,
    net_amount: Decimal,
    vat_amount: Decimal,
    gross_amount: Decimal,
    is_en: bool,
) -> str | None:
    """Detect EHF invoices whose net + VAT total deviates from the gross total (BR-CO-15)."""
    if abs((abs(net_amount) + abs(vat_amount)) - abs(gross_amount)) > _ROUNDING_TOLERANCE_NOK:
        return (
            "Net amount plus VAT on the EHF invoice does not equal the total: "
            "held for manual review"
            if is_en
            else "Sum netto + mva på EHF-fakturaen stemmer ikke med totalsummen: "
            "holdt tilbake for manuell kontroll"
        )
    return None


def _check_ehf_mixed_negative_lines_reason(
    *,
    positive_lines: Sequence[IncomingLineForCoding],
    negative_lines: Sequence[IncomingLineForCoding],
    has_same_sign_lines: bool = True,
    rules: Sequence[SupplierCodingRule],
    supplier_orgnr: str | None,
    supplier_name: str,
    valid_tax_codes: dict[str, TaxCode],
    invoice_date: date | None,
    amount_nok: Decimal,
    min_confidence: Decimal,
    is_en: bool,
) -> str | None:
    """Verify dropped negative lines on mixed-sign EHFs match the same single rule & VAT rate."""
    if not negative_lines:
        return None
    if not has_same_sign_lines:
        return (
            "EHF invoice lines have the opposite sign of the invoice total: held for manual review"
            if is_en
            else "EHF-fakturalinjene har motsatt fortegn av fakturatotalen: "
            "holdt tilbake for manuell kontroll"
        )
    pos_match = match_coding_rules(
        rules=rules,
        supplier_orgnr=supplier_orgnr,
        supplier_name=supplier_name,
        lines=positive_lines,
    )
    neg_match = match_coding_rules(
        rules=rules,
        supplier_orgnr=supplier_orgnr,
        supplier_name=supplier_name,
        lines=negative_lines,
    )
    hold_msg = (
        "EHF invoice contains negative lines that do not match the same coding rule or VAT rate "
        "as the positive lines: held for manual review"
        if is_en
        else "EHF-fakturaen har negative linjer som ikke matcher samme konteringsregel eller "
        "mva-sats som de positive linjene: holdt tilbake for manuell kontroll"
    )
    if not (pos_match.all_matched and neg_match.all_matched):
        return hold_msg
    if neg_match.confidence < min_confidence:
        return hold_msg
    combined_codings = {
        (ln.account_number, ln.tax_code, ln.dimension_value_id)
        for ln in (*pos_match.lines, *neg_match.lines)
    }
    if len(combined_codings) != 1:
        return hold_msg
    for neg_prop, neg_raw in zip(neg_match.lines, negative_lines, strict=True):
        if neg_prop.rule_max_amount_nok is not None and amount_nok > neg_prop.rule_max_amount_nok:
            return hold_msg
        if neg_prop.tax_code is None or (tc := valid_tax_codes.get(neg_prop.tax_code)) is None:
            return hold_msg
        tc_kind = kind_of(tc.standard_tax_code)
        if tc_kind is CodeKind.INNGAAENDE:
            tc_pct = _tax_code_rate_percent(tc, invoice_date)
            if (
                tc_pct is not None
                and tc_pct > ZERO
                and neg_raw.vat_percent is not None
                and abs(tc_pct - neg_raw.vat_percent) > Decimal("0.05")
            ):
                return hold_msg
        elif (
            tc_kind is CodeKind.OMVENDT
            and neg_raw.vat_percent is not None
            and neg_raw.vat_percent > ZERO
        ):
            return hold_msg
    return None


async def _check_supplier_vat_registration_reason(
    db: AsyncSession,
    *,
    supplier_orgnr: str | None,
    brreg_lookup_fn: parter_warnings.LookupFn | None,
    brreg_cache: dict[str, parter_warnings.CounterpartyCheckResult] | None,
    is_en: bool,
) -> str | None:
    """Fail closed unless Enhetsregisteret positively confirms VAT registration (§ 8-1)."""
    norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
    if norm_orgnr is None:
        return (
            "Supplier is missing a valid organisation number: cannot confirm VAT "
            "registration in the Bronnoysund Register Centre before claiming input VAT "
            "(VAT Act section 8-1)"
            if is_en
            else "Mangler gyldig organisasjonsnummer på leverandøren: kan ikke bekrefte "
            "mva-registrering i Brønnøysundregistrene før inngående mva føres "
            "(merverdiavgiftsloven § 8-1)"
        )
    try:
        valid_supplier_orgnr = validate_orgnr(norm_orgnr)
    except InvalidOrgnrError:
        return (
            f"Supplier organisation number ({norm_orgnr}) has an invalid check digit: "
            "cannot confirm VAT registration"
            if is_en
            else f"Leverandørens organisasjonsnummer ({norm_orgnr}) har ugyldig "
            "kontrollsiffer: kan ikke bekrefte mva-registrering"
        )

    cached_check = brreg_cache.get(valid_supplier_orgnr) if brreg_cache is not None else None
    if cached_check is not None:
        check = cached_check
    else:
        await release_db_before_io(db)
        check = await parter_warnings.check_orgnr(
            valid_supplier_orgnr,
            charges_vat=True,
            lookup_fn=brreg_lookup_fn,
        )
        if brreg_cache is not None:
            brreg_cache[valid_supplier_orgnr] = check

    if check.register_status == "utilgjengelig":
        return (
            "Could not verify the supplier's VAT registration in Enhetsregisteret "
            "right now: held for manual review"
            if is_en
            else "Fikk ikke bekreftet leverandørens mva-registrering i "
            "Enhetsregisteret akkurat nå: holdt tilbake for manuell kontroll"
        )
    if check.register_status in ("slettet", "ikke_funnet") or check.bankrupt:
        return (
            "Supplier is deleted, in bankruptcy proceedings, or not found in "
            "Enhetsregisteret: held for manual review"
            if is_en
            else "Leverandøren er slettet, under konkursbehandling eller ikke funnet "
            "i Enhetsregisteret: holdt tilbake for manuell kontroll"
        )
    if check.registered_in_vat_register is False:
        return (
            "Supplier is not registered in the VAT Register at the Bronnoysund "
            "Register Centre: input VAT deduction is held back (VAT Act section 8-1)"
            if is_en
            else "Leverandøren er ikke registrert i Merverdiavgiftsregisteret i "
            "Brønnøysundregistrene: fradrag for inngående mva holdes tilbake "
            "(merverdiavgiftsloven § 8-1)"
        )
    if check.registered_in_vat_register is not True:
        return (
            "Could not confirm the supplier's VAT registration in Enhetsregisteret: "
            "held for manual review (VAT Act section 8-1)"
            if is_en
            else "Fikk ikke bekreftet leverandørens mva-registrering i "
            "Enhetsregisteret: holdt tilbake for manuell kontroll "
            "(merverdiavgiftsloven § 8-1)"
        )
    return None


async def _lock_phase2_company_and_mail_trust(
    db: AsyncSession,
    *,
    company: Company,
    has_eligible_mail: bool,
) -> tuple[Company, frozenset[str], list[str]]:
    """Lock ``Company`` (and inbox allowlist if needed) FOR SHARE in parent-to-child order.

    Prevents stale ``expire_on_commit=False`` attributes from bypassing closed-company,
    ``ki_enabled``, VAT-registration, or revoked-sender checks across Phase 1 I/O.
    """
    fresh_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if fresh_company is None:
        raise AutopostDisabledError(
            "Selskapet er stengt eller finnes ikke lenger, så automatisk bokføring ble stoppet."
        )
    member_emails: frozenset[str] = frozenset()
    allowed_senders: list[str] = []
    if has_eligible_mail:
        if not getattr(fresh_company, "is_test", False):
            raw_allowed = await db.scalar(
                select(CompanyInboxAddress.allowed_senders_json)
                .where(CompanyInboxAddress.company_id == fresh_company.id)
                .with_for_update(read=True)
            )
            if raw_allowed:
                allowed_senders = mottak_service.parse_allowed_senders(raw_allowed)
        member_emails = await mottak_service.verified_member_emails(db, company_id=fresh_company.id)
    return fresh_company, member_emails, allowed_senders


def _phase2_drift_reason(
    *,
    item: IncomingEvaluation,
    settings: AutopostSettings,
    initial_require_vat_reg: bool,
    valid_accounts: dict[str, Account],
    valid_tax_codes: dict[str, TaxCode],
    active_dim_ids: set[int],
    locked_rules_by_id: dict[int, SupplierCodingRule] | None = None,
    company: Company | None = None,
    mail_doc: IncomingMailDocument | None = None,
    member_emails: frozenset[str] = frozenset(),
    allowed_senders: Sequence[str] = (),
) -> str | None:
    """Re-verify locked company, settings, rules, mail trust, and active accounts/tax/dims."""
    if company is not None:
        if not company.ki_enabled and item.coding_source in (
            AutopostCodingSource.KI,
            AutopostCodingSource.BLANDET,
        ):
            return "KI ble slått av for selskapet underveis"
        if item.invoice_date is not None:
            allowed_codes = vatstatus.allowed_tax_codes_on(company, item.invoice_date)
            if allowed_codes is not None and any(
                ln.tax_code is not None and ln.tax_code not in allowed_codes for ln in item.lines
            ):
                return "Selskapets mva-registrering ble endret underveis"
    if item.source_kind is AutopostSourceKind.EPOST and mail_doc is not None:
        trust = mottak_service.evaluate_sender_trust(
            sender_email=mail_doc.sender_email,
            envelope_from=mail_doc.envelope_from,
            reply_to=mail_doc.reply_to,
            spf_result=mail_doc.spf_result,
            dkim_result=mail_doc.dkim_result,
            dmarc_result=mail_doc.dmarc_result,
            member_emails=member_emails,
            allowed_senders=allowed_senders,
            source_kind=mail_doc.source_kind,
        )
        if trust.trust in (SenderTrust.ADVARSEL, SenderTrust.UKJENT):
            return "E-postavsenderen er ikke lenger godkjent for automatisk bokføring"
    distinct_codings = {
        (ln.account_number, ln.tax_code, ln.dimension_value_id) for ln in item.lines
    }
    claims_input_vat = any(
        ln.tax_code is not None
        and (tc := valid_tax_codes.get(ln.tax_code)) is not None
        and kind_of(tc.standard_tax_code) is CodeKind.INNGAAENDE
        for ln in item.lines
    )
    settings_drift = (
        item.amount_nok > settings.max_auto_amount_nok
        or item.confidence < settings.min_confidence
        or (settings.require_supplier_rule and item.coding_source is not AutopostCodingSource.REGEL)
        or (settings.book_as_supplier_invoice and not (item.invoice_number or "").strip())
        or (
            not settings.book_as_supplier_invoice
            and (item.is_credit_note or len(distinct_codings) > 1)
        )
        or (
            settings.require_vat_registered_supplier
            and not initial_require_vat_reg
            and claims_input_vat
        )
    )
    coding_drift = any(
        ln.account_number not in valid_accounts
        or ln.tax_code not in valid_tax_codes
        or (ln.dimension_value_id is not None and ln.dimension_value_id not in active_dim_ids)
        for ln in item.lines
    )
    rule_drift = False
    if locked_rules_by_id is not None:
        norm_orgnr = _clean_orgnr_for_match(item.supplier_orgnr)
        supplier_name_low = item.supplier_name.casefold()
        for ln in item.lines:
            if ln.matched_rule_id is None:
                continue
            rule = locked_rules_by_id.get(ln.matched_rule_id)
            if (
                rule is None
                or not rule.active
                or rule.account_number != ln.account_number
                or rule.tax_code != ln.tax_code
                or rule.dimension_value_id != ln.dimension_value_id
                or (rule.max_amount_nok is not None and item.amount_nok > rule.max_amount_nok)
                or not _rule_matches(
                    rule,
                    norm_orgnr=norm_orgnr,
                    supplier_name_low=supplier_name_low,
                    line_text_low=ln.description.casefold(),
                )
            ):
                rule_drift = True
                break
    if coding_drift:
        return "Konto, mva-kode eller dimensjon ble deaktivert eller endret underveis"
    if rule_drift:
        return "Leverandørregelen ble endret, deaktivert eller slettet underveis"
    if settings_drift:
        return "Innstillinger for automatisk bokføring ble endret underveis"
    return None


async def _load_valid_purchase_accounts_and_tax(
    db: AsyncSession, company: Company
) -> tuple[dict[str, Account], dict[str, TaxCode], set[int]]:
    accounts = list(
        await db.scalars(
            select(Account).where(Account.company_id == company.id, Account.is_active.is_(True))
        )
    )
    valid_accounts = {
        a.account_number: a
        for a in accounts
        if a.account_number not in kontoplan.LOCKED_ACCOUNTS
        and a.account_type in (AccountType.KOSTNAD, AccountType.EIENDEL, AccountType.GJELD)
    }
    tax_codes = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    )
    # Exclude output codes and 100 %-VAT-only import codes (14/15): the latter
    # post the entire gross amount to 2710 and must never be auto-posted.
    valid_tax_codes = {
        t.code: t
        for t in tax_codes
        if kind_of(t.standard_tax_code) is not CodeKind.UTGAAENDE
        and not ((seed := TAX_CODES_BY_CODE.get(t.standard_tax_code)) is not None and seed.vat_only)
    }
    active_dim_ids = set(
        await db.scalars(
            select(DimensionValue.id)
            .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
            .where(
                DimensionType.company_id == company.id,
                DimensionType.is_active.is_(True),
                DimensionValue.is_active.is_(True),
            )
        )
    )
    return valid_accounts, valid_tax_codes, active_dim_ids
