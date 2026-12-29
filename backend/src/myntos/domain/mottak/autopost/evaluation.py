"""Read-only evaluation and batch preview for incoming EHF and email invoices."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import oslo_today as today_oslo
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.formatting import format_decimal
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.models import Account, Company, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak.autopost_models import (
    AutopostCodingSource,
    AutopostSettings,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentStatus,
)
from myntos.domain.mottak.service import SenderTrust
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import DocumentStorage

from .gates import (
    _check_ehf_mixed_negative_lines_reason,
    _check_period_open_reason,
    _check_supplier_vat_registration_reason,
    _check_vat_consistency_reasons,
    _ehf_totals_mismatch_reason,
    _find_duplicate_reason,
    _load_valid_purchase_accounts_and_tax,
)
from .gates import (
    _mail_buyer_mismatch_reason as _mail_buyer_mismatch_reason,
)
from .parsing import _ki_suggest_line, _parse_ehf_lines, _parse_ehf_mixed_negative_lines
from .rules import get_settings, list_rules, match_coding_rules
from .types import (
    _ROUNDING_TOLERANCE_NOK,
    AutopostPreviewBatch,
    CodedLineProposal,
    IncomingEvaluation,
    IncomingLineForCoding,
    KiAskFn,
    _clean_orgnr_for_match,
    _kr,
    logger,
)


def _pkg_today_oslo() -> date:
    """Resolve ``today_oslo`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.domain.mottak.autopost")
    fn = getattr(pkg, "today_oslo", today_oslo)
    result: date = fn()
    return result


async def _evaluate_parsed_invoice(
    db: AsyncSession,
    *,
    company: Company,
    settings: AutopostSettings,
    rules: Sequence[SupplierCodingRule],
    valid_accounts: dict[str, Account],
    valid_tax_codes: dict[str, TaxCode],
    active_dim_ids: set[int],
    source_kind: AutopostSourceKind,
    source_id: int,
    invoice_number: str | None,
    invoice_date: date | None,
    due_date: date | None,
    supplier_name: str,
    supplier_orgnr: str | None,
    currency: str,
    amount_nok: Decimal,
    is_credit_note: bool,
    lines: Sequence[IncomingLineForCoding],
    lines_match_total: bool,
    verify_printed_vat: bool = False,
    doc_vat_amount: Decimal | None = None,
    has_multiple_tax_subtotals: bool = False,
    extra_hold_reasons: Sequence[str] = (),
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
    brreg_cache: dict[str, parter_warnings.CounterpartyCheckResult] | None = None,
) -> IncomingEvaluation:
    """Evaluate coding and every deterministic safety gate for one incoming invoice."""
    lang = current_language()
    is_en = lang == "en"
    hold_reasons: list[str] = list(extra_hold_reasons)

    # 1. Currency & basic amounts/dates
    if currency != "NOK":
        hold_reasons.append(
            f"Invoice is in foreign currency ({currency}) and is held for manual currency review"
            if is_en
            else f"Fakturaen er i utenlandsk valuta ({currency}) og holdes tilbake for manuell "
            "valutakontroll"
        )
    if amount_nok <= ZERO:
        hold_reasons.append(
            "Amount could not be read or is 0.00 NOK: requires manual review"
            if is_en
            else "Beløpet kunne ikke leses eller er 0,00 kr: krever manuell kontroll"
        )
    if invoice_date is None:
        hold_reasons.append(
            "Missing invoice date: cannot verify accounting period"
            if is_en
            else "Mangler fakturadato: kan ikke kontrollere regnskapsperiode"
        )
    if settings.book_as_supplier_invoice and not (invoice_number or "").strip():
        hold_reasons.append(
            "Missing invoice number: requires manual registration to post to account 2400"
            if is_en
            else "Mangler fakturanummer: krever manuell registrering for å føre på konto 2400"
        )

    # 2. Deterministic rule matching across every line
    match_res = match_coding_rules(
        rules=rules,
        supplier_orgnr=supplier_orgnr,
        supplier_name=supplier_name,
        lines=lines,
    )
    final_lines: list[CodedLineProposal] = list(match_res.lines)

    # 3. Optional KI fallback ONLY when a KI plugin (or test hook) is active,
    # company.ki_enabled is true, and require_supplier_rule is false.
    ki_available = ki_ask_fn is not None or ext.has_ki_plugin()
    used_ki = False
    used_rule = any(ln.source is AutopostCodingSource.REGEL for ln in final_lines)
    if (
        not match_res.all_matched
        and not settings.require_supplier_rule
        and company.ki_enabled
        and ki_available
    ):
        await release_db_before_io(db)
        for idx, proposal in enumerate(final_lines):
            if proposal.account_number is not None:
                continue
            raw_line = lines[idx]
            ki_prop = await _ki_suggest_line(
                db,
                company=company,
                supplier_name=supplier_name,
                supplier_orgnr=supplier_orgnr,
                line=raw_line,
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                invoice_date=invoice_date,
                ki_ask_fn=ki_ask_fn,
            )
            if ki_prop is not None:
                final_lines[idx] = ki_prop
                used_ki = True

    if used_rule and used_ki:
        coding_source = AutopostCodingSource.BLANDET
    elif used_ki:
        coding_source = AutopostCodingSource.KI
    else:
        coding_source = AutopostCodingSource.REGEL

    all_coded = bool(final_lines) and all(
        ln.account_number is not None and ln.tax_code is not None for ln in final_lines
    )
    confidence = (
        min((ln.confidence for ln in final_lines), default=Decimal("0.000"))
        if all_coded
        else Decimal("0.000")
    )

    # Verify EHF line totals when splitting across multiple different accounts/VAT codes
    distinct_codings = {
        (ln.account_number, ln.tax_code, ln.dimension_value_id) for ln in final_lines if all_coded
    }
    if not lines_match_total and len(distinct_codings) > 1:
        hold_reasons.append(
            "Sum of EHF lines differs from the invoice total (for example due to document "
            "discounts or charges) and cannot be split automatically across multiple accounts"
            if is_en
            else "Summen av EHF-linjene avviker fra fakturatotalen (for eksempel ved "
            "dokumentrabatt eller gebyr) og kan ikke fordeles automatisk på flere kontoer"
        )

    # 4. Coding completeness & confidence check
    if not all_coded:
        if settings.require_supplier_rule:
            hold_reasons.append(
                "No active supplier rule matched all lines on the invoice, and settings require "
                "a supplier rule"
                if is_en
                else "Ingen aktiv leverandørregel traff alle linjene på fakturaen, og "
                "innstillingen krever leverandørregel"
            )
        elif not company.ki_enabled or not ki_available:
            hold_reasons.append(
                (
                    "No supplier rule matched the invoice, and AI is turned off for this company"
                    if not company.ki_enabled
                    else "No supplier rule matched the invoice"
                )
                if is_en
                else (
                    "Ingen leverandørregel traff fakturaen, og KI er slått av for selskapet"
                    if not company.ki_enabled
                    else "Ingen leverandørregel traff fakturaen"
                )
            )
        else:
            hold_reasons.append(
                "Neither a supplier rule nor AI found valid coding for all invoice lines"
                if is_en
                else "Verken leverandørregel eller KI fant gyldig kontering for alle fakturalinjene"
            )
    elif confidence < settings.min_confidence:
        conf_pct = int((confidence * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        min_pct = int(
            (settings.min_confidence * Decimal("100")).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        hold_reasons.append(
            f"Confidence ({conf_pct}%) is below the threshold for automatic posting ({min_pct}%)"
            if is_en
            else f"Sikkerheten ({conf_pct} %) er lavere enn kravet for automatisk bokføring "
            f"({min_pct} %)"
        )

    # Validate accounts/tax/dimensions referenced by rules are still active
    for ln in final_lines:
        if ln.account_number is not None and ln.account_number not in valid_accounts:
            hold_reasons.append(
                f"Account {ln.account_number} in the rule is no longer active or valid in the "
                "chart of accounts"
                if is_en
                else f"Konto {ln.account_number} i regelen er ikke lenger aktiv eller gyldig "
                "i kontoplanen"
            )
        if ln.tax_code is not None and ln.tax_code not in valid_tax_codes:
            seed_tc = TAX_CODES_BY_CODE.get(ln.tax_code)
            if seed_tc is not None and seed_tc.vat_only:
                hold_reasons.append(
                    f"VAT code {ln.tax_code} (100% import VAT) cannot be auto-posted and "
                    "requires manual review"
                    if is_en
                    else f"Mva-kode {ln.tax_code} (100 % innførselsmva) kan ikke bokføres "
                    "automatisk og krever manuell kontroll"
                )
            else:
                hold_reasons.append(
                    f"VAT code {ln.tax_code} in the rule is not valid for purchases"
                    if is_en
                    else f"Mva-kode {ln.tax_code} i regelen er ikke gyldig for kjøp"
                )
        if ln.dimension_value_id is not None and ln.dimension_value_id not in active_dim_ids:
            hold_reasons.append(
                f"Dimension value (#{ln.dimension_value_id}) in the rule is deactivated or deleted"
                if is_en
                else f"Dimensjonsverdien (#{ln.dimension_value_id}) i regelen er deaktivert "
                "eller slettet"
            )

    hold_reasons.extend(
        _check_vat_consistency_reasons(
            final_lines=final_lines,
            raw_lines=lines,
            distinct_codings=distinct_codings,
            valid_tax_codes=valid_tax_codes,
            invoice_date=invoice_date,
            amount_nok=amount_nok,
            verify_printed_vat=verify_printed_vat,
            doc_vat_amount=doc_vat_amount,
            has_multiple_tax_subtotals=has_multiple_tax_subtotals,
            lines_match_total=lines_match_total,
            is_en=is_en,
        )
    )

    # Multi-line coding requires booking as supplier invoice (2400)
    if not settings.book_as_supplier_invoice and len(distinct_codings) > 1:
        hold_reasons.append(
            "Invoice is coded across multiple accounts or VAT codes and requires booking as a "
            "supplier invoice (account 2400)"
            if is_en
            else "Fakturaen er kontert på flere ulike kontoer/mva-koder og krever bokføring som "
            "leverandørfaktura (konto 2400)"
        )

    # 5. Amount ceiling checks (company setting + matched rules)
    if amount_nok > ZERO:
        if amount_nok > settings.max_auto_amount_nok:
            hold_reasons.append(
                f"Amount ({_kr(amount_nok)} NOK) exceeds the maximum limit for automatic posting "
                f"({_kr(settings.max_auto_amount_nok)} NOK)"
                if is_en
                else f"Beløpet ({_kr(amount_nok)} kr) overstiger maksgrensen for automatisk "
                f"bokføring ({_kr(settings.max_auto_amount_nok)} kr)"
            )
        seen_rule_caps: set[int] = set()
        for ln in final_lines:
            if (
                ln.matched_rule_id is not None
                and ln.rule_max_amount_nok is not None
                and ln.matched_rule_id not in seen_rule_caps
                and amount_nok > ln.rule_max_amount_nok
            ):
                seen_rule_caps.add(ln.matched_rule_id)
                hold_reasons.append(
                    f"Amount ({_kr(amount_nok)} NOK) exceeds the maximum limit on supplier rule "
                    f"#{ln.matched_rule_id} ({_kr(ln.rule_max_amount_nok)} NOK)"
                    if is_en
                    else f"Beløpet ({_kr(amount_nok)} kr) overstiger maksgrensen på "
                    f"leverandørregel #{ln.matched_rule_id} ({_kr(ln.rule_max_amount_nok)} kr)"
                )

    # 6. Period lock & closed financial year check
    if invoice_date is not None:
        period_reason = await _check_period_open_reason(db, company=company, on=invoice_date)
        if period_reason is not None:
            hold_reasons.append(period_reason)

    # 7. Duplicate invoice check
    if amount_nok > ZERO:
        dup_reason = await _find_duplicate_reason(
            db,
            company=company,
            supplier_orgnr=supplier_orgnr,
            supplier_name=supplier_name,
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            amount_nok=amount_nok,
        )
        if dup_reason is not None:
            hold_reasons.append(dup_reason)

    # 8. Buyer & Supplier VAT registration check (covers both domestic input VAT and
    # reverse-charge VAT codes such as 86/81/83/88/91 when the buyer is unregistered).
    if invoice_date is not None:
        allowed_codes = vatstatus.allowed_tax_codes_on(company, invoice_date)
        if allowed_codes is not None:
            for ln in final_lines:
                if ln.tax_code is not None and ln.tax_code not in allowed_codes:
                    reason_nb = vatstatus.code_refusal_reason(company, ln.tax_code, invoice_date)
                    hold_reasons.append(
                        translate_error_detail("tax_code_not_allowed", reason_nb, language=lang)
                        if is_en
                        else reason_nb
                    )

    claims_input_vat = any(
        ln.tax_code is not None
        and (tax := valid_tax_codes.get(ln.tax_code)) is not None
        and kind_of(tax.standard_tax_code) is CodeKind.INNGAAENDE
        for ln in final_lines
    )
    if (
        claims_input_vat
        and invoice_date is not None
        and vatstatus.registered_on(company, invoice_date)
        and settings.require_vat_registered_supplier
    ):
        vat_reg_reason = await _check_supplier_vat_registration_reason(
            db,
            supplier_orgnr=supplier_orgnr,
            brreg_lookup_fn=brreg_lookup_fn,
            brreg_cache=brreg_cache,
            is_en=is_en,
        )
        if vat_reg_reason is not None:
            hold_reasons.append(vat_reg_reason)

    # Credit notes cannot be booked via direct outflow cash-flow (record_cash_flow
    # always posts CashFlowDirection.UT, which would invert the sign of expenses,
    # VAT, and bank). Require supplier-invoice mode or manual review.
    if is_credit_note and not settings.book_as_supplier_invoice:
        hold_reasons.append(
            "Supplier credit notes cannot be auto-posted directly against bank or cash: "
            "enable accounts payable (account 2400) or book manually"
            if is_en
            else "Leverandørkreditnota kan ikke autobokføres direkte mot bank/kontant: "
            "slå på leverandørreskontro (konto 2400) eller bokfør manuelt"
        )

    # Deduplicate reasons preserving order
    unique_reasons = tuple(dict.fromkeys(hold_reasons))
    return IncomingEvaluation(
        source_kind=source_kind,
        source_id=source_id,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        supplier_name=supplier_name,
        supplier_orgnr=supplier_orgnr,
        currency=currency,
        amount_nok=amount_nok,
        is_credit_note=is_credit_note,
        eligible=len(unique_reasons) == 0,
        confidence=confidence,
        coding_source=coding_source,
        primary_rule_id=match_res.primary_rule_id,
        lines=tuple(final_lines),
        hold_reasons=unique_reasons,
        payment_reference=payment_reference,
        supplier_bank_account=supplier_bank_account,
    )


def _has_conflicting_signs(*values: Decimal | None) -> bool:
    """True when non-zero amounts carry both positive and negative signs."""
    has_pos = any(v is not None and v > ZERO for v in values)
    has_neg = any(v is not None and v < ZERO for v in values)
    return has_pos and has_neg


async def _evaluate_ehf_document(
    db: AsyncSession,
    *,
    company: Company,
    settings: AutopostSettings,
    rules: Sequence[SupplierCodingRule],
    valid_accounts: dict[str, Account],
    valid_tax_codes: dict[str, TaxCode],
    active_dim_ids: set[int],
    ehf_doc: PeppolIncomingDocument,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
    brreg_cache: dict[str, parter_warnings.CounterpartyCheckResult] | None = None,
) -> IncomingEvaluation:
    is_en = current_language() == "en"
    extra_holds: list[str] = []
    if _has_conflicting_signs(ehf_doc.gross_amount, ehf_doc.net_amount, ehf_doc.vat_amount):
        extra_holds.append(
            "Invoice totals have conflicting signs (net, VAT, and total): held for manual review"
            if is_en
            else "Beløpene på fakturaen har motstridende fortegn (netto, mva og totalt): "
            "holdt tilbake for manuell kontroll"
        )
    elif (
        totals_reason := _ehf_totals_mismatch_reason(
            net_amount=ehf_doc.net_amount,
            vat_amount=ehf_doc.vat_amount,
            gross_amount=ehf_doc.gross_amount,
            is_en=is_en,
        )
    ) is not None:
        extra_holds.append(totals_reason)
    if ehf_doc.ehf_xml and "PrepaidAmount" in ehf_doc.ehf_xml:
        try:
            parsed_ehf = ubl_reader.parse_ehf(
                ehf_doc.ehf_xml.encode("utf-8"), fallback_sender=ehf_doc.seller_peppol_id
            )
            if parsed_ehf.prepaid_amount != ZERO:
                prepaid_abs = abs(parsed_ehf.prepaid_amount)
                extra_holds.append(
                    f"Invoice carries a prepaid amount ({_kr(prepaid_abs)} "
                    f"{ehf_doc.currency}) and requires manual review to avoid double payment"
                    if is_en
                    else f"Fakturaen har et forhåndsbetalt beløp ({_kr(prepaid_abs)} "
                    f"{ehf_doc.currency}) og krever manuell kontroll for å unngå dobbeltbetaling"
                )
        except ubl_reader.InvalidEhfXmlError:
            extra_holds.append(
                "Invoice contains PrepaidAmount that could not be verified: held for manual review"
                if is_en
                else "Fakturaen inneholder forhåndsbetalt beløp som ikke kunne kontrolleres: "
                "holdt tilbake for manuell kontroll"
            )

    # Mirror peppol.incoming_service: a UBL Invoice (380) with negative totals
    # is economically a credit note and must never be auto-booked as a positive expense.
    is_credit_note = (
        ehf_doc.document_type is IncomingDocumentType.KREDITNOTA
        or ehf_doc.gross_amount < ZERO
        or (ehf_doc.gross_amount == ZERO and ehf_doc.net_amount < ZERO)
    )
    lines, lines_match_total = _parse_ehf_lines(ehf_doc)
    mixed_neg_lines, has_same_sign_lines = _parse_ehf_mixed_negative_lines(ehf_doc)
    subtotals_raw = ehf_doc.tax_subtotals_json or "[]"
    subtotal_rates = ubl_reader.tax_subtotal_rates(subtotals_raw)
    multi_subtotals = ubl_reader.has_multiple_tax_subtotals(subtotals_raw)
    if len(subtotal_rates) == 1:
        single_rate = subtotal_rates[0].quantize(Decimal("0.01"))
        lines = [
            IncomingLineForCoding(
                line_id=ln.line_id,
                description=ln.description,
                net_amount=ln.net_amount,
                vat_amount=ln.vat_amount,
                gross_amount=ln.gross_amount,
                vat_percent=single_rate,
            )
            if ln.vat_percent is None
            else ln
            for ln in lines
        ]
    cleaned_seller_name = (
        email_parser._clean_single_line(ehf_doc.seller_name, limit=255) or "Ukjent leverandør"
    )
    cleaned_invoice_number = (
        email_parser._clean_single_line(ehf_doc.invoice_number, limit=128) or None
    )
    cleaned_payment_ref = (
        email_parser._clean_single_line(ehf_doc.payment_reference, limit=64) or None
    )
    amount_nok = quantize_money(abs(ehf_doc.gross_amount)) if ehf_doc.currency == "NOK" else ZERO
    if mixed_neg_lines:
        neg_reason = _check_ehf_mixed_negative_lines_reason(
            positive_lines=lines,
            negative_lines=mixed_neg_lines,
            has_same_sign_lines=has_same_sign_lines,
            rules=rules,
            supplier_orgnr=ehf_doc.seller_orgnr,
            supplier_name=cleaned_seller_name,
            valid_tax_codes=valid_tax_codes,
            invoice_date=ehf_doc.issue_date,
            amount_nok=amount_nok,
            min_confidence=settings.min_confidence,
            is_en=is_en,
        )
        if neg_reason is not None:
            extra_holds.append(neg_reason)
    return await _evaluate_parsed_invoice(
        db,
        company=company,
        settings=settings,
        rules=rules,
        valid_accounts=valid_accounts,
        valid_tax_codes=valid_tax_codes,
        active_dim_ids=active_dim_ids,
        source_kind=AutopostSourceKind.EHF,
        source_id=ehf_doc.id,
        invoice_number=cleaned_invoice_number,
        invoice_date=ehf_doc.issue_date,
        due_date=ehf_doc.due_date,
        supplier_name=cleaned_seller_name,
        supplier_orgnr=ehf_doc.seller_orgnr,
        currency=ehf_doc.currency,
        amount_nok=amount_nok,
        is_credit_note=is_credit_note,
        lines=lines,
        lines_match_total=lines_match_total,
        verify_printed_vat=True,
        doc_vat_amount=quantize_money(abs(ehf_doc.vat_amount))
        if ehf_doc.currency == "NOK"
        else None,
        has_multiple_tax_subtotals=multi_subtotals,
        extra_hold_reasons=extra_holds,
        payment_reference=cleaned_payment_ref,
        supplier_bank_account=ehf_doc.seller_bank_account,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
        brreg_cache=brreg_cache,
    )


async def _evaluate_mail_document(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    settings: AutopostSettings,
    rules: Sequence[SupplierCodingRule],
    valid_accounts: dict[str, Account],
    valid_tax_codes: dict[str, TaxCode],
    active_dim_ids: set[int],
    mail_doc: IncomingMailDocument,
    member_emails: frozenset[str],
    allowed_senders: Sequence[str],
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
    brreg_cache: dict[str, parter_warnings.CounterpartyCheckResult] | None = None,
) -> IncomingEvaluation:
    extra_holds: list[str] = []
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
    is_en = current_language() == "en"
    if trust.trust is SenderTrust.ADVARSEL:
        extra_holds.append(
            "Email sender has a security warning (SPF/DKIM/DMARC or sender mismatch): "
            "held for manual review"
            if is_en
            else "E-postavsenderen har sikkerhetsvarsel (SPF/DKIM/DMARC eller avvikende avsender): "
            "holdt tilbake for manuell kontroll"
        )
    elif trust.trust is SenderTrust.UKJENT:
        extra_holds.append(
            "Email sender is not pre-approved: approve the sender or book manually to prevent "
            "unauthorised automatic posting"
            if is_en
            else "E-postavsenderen er ikke forhåndsgodkjent: godkjenn avsenderen eller bokfør "
            "manuelt for å hindre uautorisert automatisk bokføring"
        )

    reading = None
    extracted_text = ""
    if storage is not None and mail_doc.content_type == "application/pdf":
        await release_db_before_io(db)
        try:
            raw_bytes = await storage.load(mail_doc.storage_key)
            extracted = await bilag_text.extract_text_isolated(raw_bytes)
            if not extracted.is_empty:
                extracted_text = extracted.text
                reading = ext.interpret_mail_pdf(
                    extracted.text,
                    today=_pkg_today_oslo(),
                    title=extracted.title or mail_doc.filename,
                    own_orgnr=company.orgnr,
                )
        except Exception:
            logger.exception("Could not read attachment bytes for incoming mail %s", mail_doc.id)

    cleaned_seller = (
        email_parser._clean_single_line(reading.seller_name, limit=255)
        if reading and reading.seller_name
        else ""
    )
    supplier_name = (
        cleaned_seller
        or email_parser._clean_single_line(mail_doc.hint_vendor, limit=255)
        or email_parser._clean_single_line(mail_doc.sender_name, limit=255)
        or mail_doc.sender_email
    )[:255]
    supplier_orgnr: str | None = None
    own_orgnr_clean = _clean_orgnr_for_match(company.orgnr)
    if reading and reading.orgnrs:
        for candidate in reading.orgnrs:
            cand_clean = _clean_orgnr_for_match(candidate)
            if cand_clean is not None and cand_clean != own_orgnr_clean:
                supplier_orgnr = cand_clean
                break

    currency = (
        (reading.currency_code if reading and reading.currency_code else "NOK") or "NOK"
    ).strip().upper() or "NOK"
    hint_gross = (
        quantize_money(abs(mail_doc.hint_gross_amount))
        if mail_doc.hint_gross_amount is not None
        else ZERO
    )
    gross = (
        quantize_money(abs(reading.gross_amount))
        if reading and reading.gross_amount is not None
        else hint_gross
    )
    net = (
        quantize_money(abs(reading.net_amount))
        if reading and reading.net_amount is not None
        else gross
    )
    vat = (
        quantize_money(abs(reading.vat_amount))
        if reading and reading.vat_amount is not None
        else quantize_money(max(ZERO, gross - net))
    )

    if reading is not None:
        if _has_conflicting_signs(reading.gross_amount, reading.net_amount, reading.vat_amount):
            extra_holds.append(
                "PDF invoice totals have conflicting signs (net, VAT, and total): "
                "held for manual review"
                if is_en
                else "Beløpene på PDF-fakturaen har motstridende fortegn (netto, mva og totalt): "
                "holdt tilbake for manuell kontroll"
            )
        if len(reading.printed_rates) > 1:
            rates_fmt = ", ".join(
                f"{format_decimal(r * Decimal('100'), decimal_sep='.' if is_en else ',')} %"
                for r in reading.printed_rates
            )
            extra_holds.append(
                f"PDF invoice carries multiple VAT rates ({rates_fmt}): held for manual review"
                if is_en
                else f"PDF-fakturaen har flere ulike mva-satser ({rates_fmt}): "
                "holdt tilbake for manuell kontroll"
            )
        if gross > ZERO:
            if reading.vat_amount is not None and reading.vat_rate is not None:
                _, expected_vat = posting.split_gross(gross, reading.vat_rate)
                if abs(vat - expected_vat) > _ROUNDING_TOLERANCE_NOK:
                    extra_holds.append(
                        f"Printed VAT ({_kr(vat)} NOK) disagrees with VAT calculated from "
                        f"the total ({_kr(expected_vat)} NOK): held for manual review"
                        if is_en
                        else f"Mva-beløpet på PDF-fakturaen ({_kr(vat)} kr) stemmer ikke med "
                        f"beregnet mva ut fra totalsummen ({_kr(expected_vat)} kr): "
                        "holdt tilbake for manuell kontroll"
                    )
            if (
                reading.net_amount is not None
                and reading.vat_amount is not None
                and abs((net + vat) - gross) > _ROUNDING_TOLERANCE_NOK
            ):
                extra_holds.append(
                    "Net amount plus VAT on the PDF invoice does not equal the total: "
                    "held for manual review"
                    if is_en
                    else "Sum netto + mva på PDF-fakturaen stemmer ikke med totalsummen: "
                    "holdt tilbake for manuell kontroll"
                )
            elif (
                reading.net_amount is not None
                and reading.vat_amount is None
                and net > gross + _ROUNDING_TOLERANCE_NOK
            ):
                extra_holds.append(
                    "Net amount on the PDF invoice exceeds the total: held for manual review"
                    if is_en
                    else "Nettobeløpet på PDF-fakturaen overstiger totalsummen: "
                    "holdt tilbake for manuell kontroll"
                )
        buyer_reason = _mail_buyer_mismatch_reason(company, reading, extracted_text, is_en=is_en)
        if buyer_reason is not None:
            extra_holds.append(buyer_reason)

    invoice_date = (reading.invoice_date if reading else None) or mail_doc.hint_date
    due_date = reading.due_date if reading else None
    cleaned_reading_inv = (
        email_parser._clean_single_line(reading.invoice_number, limit=128)
        if reading and reading.invoice_number
        else ""
    )
    invoice_number = (
        cleaned_reading_inv
        or email_parser._clean_single_line(mail_doc.hint_invoice_number, limit=128)
        or None
    )
    raw_signed_gross = (
        reading.gross_amount
        if reading and reading.gross_amount is not None
        else mail_doc.hint_gross_amount
    )
    is_credit = (
        bool(reading.is_credit_note) if reading else bool(mail_doc.hint_is_credit_note)
    ) or (raw_signed_gross is not None and raw_signed_gross < ZERO)
    if reading is not None and not is_credit and mail_doc.hint_is_credit_note:
        extra_holds.append(
            "Email subject or filename suggests a credit note, but the PDF text does not "
            "confirm a credit note: held for manual review"
            if is_en
            else "E-postens emne eller filnavn tyder på kreditnota, mens PDF-en ikke bekrefter "
            "kreditnota: holdt tilbake for manuell kontroll"
        )
    cleaned_item_text = (
        email_parser._clean_single_line(reading.item_text, limit=255)
        if reading and reading.item_text
        else ""
    )
    desc_parts = [
        cleaned_item_text,
        mail_doc.subject or "",
        mail_doc.filename or "",
    ]
    line_desc = (
        email_parser._clean_single_line(" ".join(p for p in desc_parts if p.strip()), limit=255)
        or supplier_name
    )

    if mail_doc.sha256:
        existing_file_hits = await bilag_service.find_duplicate_attachments(
            db, company=company, digests=[mail_doc.sha256]
        )
        if existing_file_hits:
            hit = existing_file_hits[0]
            extra_holds.append(
                f"Possible duplicate: exact same file is already attached to voucher "
                f"{hit.voucher_no}"
                if is_en
                else f"Mulig duplikat: nøyaktig samme fil er allerede vedlagt bilag "
                f"{hit.voucher_no}"
            )

    lines = [
        IncomingLineForCoding(
            line_id="1",
            description=line_desc,
            net_amount=net,
            vat_amount=vat,
            gross_amount=gross,
            vat_percent=(
                (reading.vat_rate * Decimal("100")).quantize(Decimal("0.01"))
                if reading and reading.vat_rate is not None
                else None
            ),
        )
    ]
    has_verified_vat = bool(
        reading is not None
        and (
            reading.vat_amount is not None
            or (reading.net_amount is not None and reading.gross_amount is not None)
        )
    )
    return await _evaluate_parsed_invoice(
        db,
        company=company,
        settings=settings,
        rules=rules,
        valid_accounts=valid_accounts,
        valid_tax_codes=valid_tax_codes,
        active_dim_ids=active_dim_ids,
        source_kind=AutopostSourceKind.EPOST,
        source_id=mail_doc.id,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        supplier_name=supplier_name,
        supplier_orgnr=supplier_orgnr,
        currency=currency,
        amount_nok=gross if currency == "NOK" else ZERO,
        is_credit_note=is_credit,
        lines=lines,
        lines_match_total=True,
        verify_printed_vat=has_verified_vat,
        doc_vat_amount=(vat if (has_verified_vat and currency == "NOK") else None),
        extra_hold_reasons=extra_holds,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
        brreg_cache=brreg_cache,
    )


async def preview_incoming_batch(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    source_kind: AutopostSourceKind | None = None,
    ehf_ids: Sequence[int] | None = None,
    mail_ids: Sequence[int] | None = None,
    include_email: bool = True,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
) -> AutopostPreviewBatch:
    """Preview coding & hold reasons for all unbooked Mottatt items (works even when off)."""
    # Snapshot all read-only DB state upfront before any R2, PDF subprocess, LLM,
    # or Brreg HTTP I/O so Neon connections are never held idle in transaction.
    settings = await get_settings(db, company=company)
    rules = await list_rules(db, company=company, active_only=True)
    valid_accounts, valid_tax_codes, active_dim_ids = await _load_valid_purchase_accounts_and_tax(
        db, company
    )
    if ehf_ids is not None and mail_ids is None:
        mail_ids = ()
    elif mail_ids is not None and ehf_ids is None:
        ehf_ids = ()
    ehf_docs: list[PeppolIncomingDocument] = []
    ehf_id_set = sorted({int(eid) for eid in ehf_ids}) if ehf_ids is not None else None
    if source_kind in (None, AutopostSourceKind.EHF) and (ehf_id_set is None or ehf_id_set):
        reopened_ehf = await voucher_state.reversed_booked_peppol_vouchers(
            db, company_id=company.id
        )
        ehf_stmt = voucher_state.apply_status_filter(
            select(PeppolIncomingDocument).where(PeppolIncomingDocument.company_id == company.id),
            PeppolIncomingDocument,
            status=IncomingStatus.NY,
            ny_status=IncomingStatus.NY,
            bokfort_status=IncomingStatus.BOKFORT,
            reopened_vids=reopened_ehf,
        )
        if ehf_id_set is not None:
            ehf_stmt = ehf_stmt.where(PeppolIncomingDocument.id.in_(ehf_id_set))
        ehf_stmt = ehf_stmt.order_by(
            PeppolIncomingDocument.received_at.desc(),
            PeppolIncomingDocument.id.desc(),
        )
        if ehf_id_set is None:
            ehf_stmt = ehf_stmt.limit(100)
        ehf_docs = list(await db.scalars(ehf_stmt))

    mail_docs: list[IncomingMailDocument] = []
    member_emails: frozenset[str] = frozenset()
    allowed_senders: list[str] = []
    mail_id_set = sorted({int(mid) for mid in mail_ids}) if mail_ids is not None else None
    if (
        include_email
        and source_kind in (None, AutopostSourceKind.EPOST)
        and (mail_id_set is None or mail_id_set)
    ):
        reopened_mail = await voucher_state.reversed_booked_mail_vouchers(db, company_id=company.id)
        mail_stmt = voucher_state.apply_status_filter(
            select(IncomingMailDocument).where(IncomingMailDocument.company_id == company.id),
            IncomingMailDocument,
            status=MailDocumentStatus.NY,
            ny_status=MailDocumentStatus.NY,
            bokfort_status=MailDocumentStatus.BOKFORT,
            reopened_vids=reopened_mail,
        )
        if mail_id_set is not None:
            mail_stmt = mail_stmt.where(IncomingMailDocument.id.in_(mail_id_set))
        mail_stmt = mail_stmt.order_by(
            IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc()
        )
        if mail_id_set is None:
            mail_stmt = mail_stmt.limit(100)
        mail_docs = list(await db.scalars(mail_stmt))
        if mail_docs:
            member_emails = await mottak_service.verified_member_emails(db, company_id=company.id)
            if not getattr(company, "is_test", False):
                raw_allowed = await db.scalar(
                    select(CompanyInboxAddress.allowed_senders_json).where(
                        CompanyInboxAddress.company_id == company.id
                    )
                )
                if raw_allowed:
                    allowed_senders = mottak_service.parse_allowed_senders(raw_allowed)

    await release_db_before_io(db)
    brreg_cache: dict[str, parter_warnings.CounterpartyCheckResult] = {}
    items: list[IncomingEvaluation] = []
    for ehf_doc in ehf_docs:
        items.append(
            await _evaluate_ehf_document(
                db,
                company=company,
                settings=settings,
                rules=rules,
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                active_dim_ids=active_dim_ids,
                ehf_doc=ehf_doc,
                brreg_lookup_fn=brreg_lookup_fn,
                ki_ask_fn=ki_ask_fn,
                brreg_cache=brreg_cache,
            )
        )

    for mail_doc in mail_docs:
        items.append(
            await _evaluate_mail_document(
                db,
                storage,
                company=company,
                settings=settings,
                rules=rules,
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                active_dim_ids=active_dim_ids,
                mail_doc=mail_doc,
                member_emails=member_emails,
                allowed_senders=allowed_senders,
                brreg_lookup_fn=brreg_lookup_fn,
                ki_ask_fn=ki_ask_fn,
                brreg_cache=brreg_cache,
            )
        )

    eligible_count = sum(1 for item in items if item.eligible)
    held_count = len(items) - eligible_count
    return AutopostPreviewBatch(
        settings_enabled=settings.enabled,
        eligible_count=eligible_count,
        held_count=held_count,
        items=tuple(items),
    )
