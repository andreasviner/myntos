"""Read-only evaluation and batch preview for incoming EHF and email invoices."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.formatting import format_decimal
from myntos.core.i18n import current_language
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.models import Account, Company, TaxCode
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.autopost_models import (
    AutopostCodingSource,
    AutopostSettings,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mottak.service import SenderTrust
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.storage.base import DocumentStorage

from .gates import (
    _check_period_open_reason,
    _find_duplicate_reason,
    _load_valid_purchase_accounts_and_tax,
)
from .parsing import _ki_suggest_line, _parse_ehf_lines, _tax_code_rate_percent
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
    today_oslo,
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
        if extracted_text and own_orgnr in re.sub(r"\D", "", extracted_text):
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
    extra_hold_reasons: Sequence[str] = (),
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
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

    # 3. Optional Løynd KI fallback ONLY when company.ki_enabled and not require_supplier_rule
    used_ki = False
    used_rule = any(ln.source is AutopostCodingSource.REGEL for ln in final_lines)
    if not match_res.all_matched and not settings.require_supplier_rule and company.ki_enabled:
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
        elif not company.ki_enabled:
            hold_reasons.append(
                "No supplier rule matched the invoice, and AI is turned off for this company"
                if is_en
                else "Ingen leverandørregel traff fakturaen, og KI er slått av for selskapet"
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
        elif (
            verify_printed_vat
            and ln.tax_code is not None
            and ln.gross_amount > ZERO
            and (tc := valid_tax_codes.get(ln.tax_code)) is not None
            and kind_of(tc.standard_tax_code) is CodeKind.INNGAAENDE
        ):
            tc_pct = _tax_code_rate_percent(tc, invoice_date)
            if tc_pct is not None and tc_pct > ZERO:
                _, calc_vat = posting.split_gross(ln.gross_amount, tc_pct / Decimal("100"))
                if abs(calc_vat - ln.vat_amount) > _ROUNDING_TOLERANCE_NOK or (
                    ln.vat_amount == ZERO and calc_vat > ZERO
                ):
                    hold_reasons.append(
                        f"Printed VAT ({_kr(ln.vat_amount)} NOK) deviates from VAT calculated "
                        f"for code {ln.tax_code} ({_kr(calc_vat)} NOK): held for manual review"
                        if is_en
                        else f"Mva-beløpet på fakturaen ({_kr(ln.vat_amount)} kr) avviker fra "
                        f"beregnet mva for mva-kode {ln.tax_code} ({_kr(calc_vat)} kr): "
                        "holdt tilbake for manuell kontroll"
                    )
        if ln.dimension_value_id is not None and ln.dimension_value_id not in active_dim_ids:
            hold_reasons.append(
                f"Dimension value (#{ln.dimension_value_id}) in the rule is deactivated or deleted"
                if is_en
                else f"Dimensjonsverdien (#{ln.dimension_value_id}) i regelen er deaktivert "
                "eller slettet"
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
        norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
        if norm_orgnr is None:
            hold_reasons.append(
                "Supplier is missing a valid organisation number: cannot confirm VAT "
                "registration in the Bronnoysund Register Centre before claiming input VAT "
                "(VAT Act section 8-1)"
                if is_en
                else "Mangler gyldig organisasjonsnummer på leverandøren: kan ikke bekrefte "
                "mva-registrering i Brønnøysundregistrene før inngående mva føres "
                "(merverdiavgiftsloven § 8-1)"
            )
        else:
            try:
                valid_supplier_orgnr = validate_orgnr(norm_orgnr)
            except InvalidOrgnrError:
                hold_reasons.append(
                    f"Supplier organisation number ({norm_orgnr}) has an invalid check digit: "
                    "cannot confirm VAT registration"
                    if is_en
                    else f"Leverandørens organisasjonsnummer ({norm_orgnr}) har ugyldig "
                    "kontrollsiffer: kan ikke bekrefte mva-registrering"
                )
            else:
                check = await parter_warnings.check_orgnr(
                    valid_supplier_orgnr,
                    charges_vat=True,
                    lookup_fn=brreg_lookup_fn,
                )
                if check.register_status == "utilgjengelig":
                    hold_reasons.append(
                        "Could not verify the supplier's VAT registration in Enhetsregisteret "
                        "right now: held for manual review"
                        if is_en
                        else "Fikk ikke bekreftet leverandørens mva-registrering i "
                        "Enhetsregisteret akkurat nå: holdt tilbake for manuell kontroll"
                    )
                elif check.register_status in ("slettet", "ikke_funnet") or check.bankrupt:
                    hold_reasons.append(
                        "Supplier is deleted, in bankruptcy proceedings, or not found in "
                        "Enhetsregisteret: held for manual review"
                        if is_en
                        else "Leverandøren er slettet, under konkursbehandling eller ikke funnet "
                        "i Enhetsregisteret: holdt tilbake for manuell kontroll"
                    )
                elif check.registered_in_vat_register is False:
                    hold_reasons.append(
                        "Supplier is not registered in the VAT Register at the Bronnoysund "
                        "Register Centre: input VAT deduction is held back (VAT Act section 8-1)"
                        if is_en
                        else "Leverandøren er ikke registrert i Merverdiavgiftsregisteret i "
                        "Brønnøysundregistrene: fradrag for inngående mva holdes tilbake "
                        "(merverdiavgiftsloven § 8-1)"
                    )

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
) -> IncomingEvaluation:
    lines, lines_match_total = _parse_ehf_lines(ehf_doc)
    amount_nok = quantize_money(abs(ehf_doc.gross_amount)) if ehf_doc.currency == "NOK" else ZERO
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
        invoice_number=ehf_doc.invoice_number,
        invoice_date=ehf_doc.issue_date,
        due_date=ehf_doc.due_date,
        supplier_name=ehf_doc.seller_name,
        supplier_orgnr=ehf_doc.seller_orgnr,
        currency=ehf_doc.currency,
        amount_nok=amount_nok,
        is_credit_note=ehf_doc.document_type is IncomingDocumentType.KREDITNOTA,
        lines=lines,
        lines_match_total=lines_match_total,
        payment_reference=ehf_doc.payment_reference,
        supplier_bank_account=ehf_doc.seller_bank_account,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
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

    supplier_name = (
        (reading.seller_name if reading and reading.seller_name else None)
        or mail_doc.sender_name
        or mail_doc.sender_email
    )[:255]
    supplier_orgnr: str | None = None
    if reading and reading.orgnrs:
        for candidate in reading.orgnrs:
            if candidate != company.orgnr:
                supplier_orgnr = candidate
                break

    currency = (reading.currency_code if reading and reading.currency_code else "NOK") or "NOK"
    gross = (
        quantize_money(abs(reading.gross_amount))
        if reading and reading.gross_amount is not None
        else ZERO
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
        if reading.gross_amount is not None and gross > ZERO:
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
        buyer_reason = _mail_buyer_mismatch_reason(company, reading, extracted_text, is_en=is_en)
        if buyer_reason is not None:
            extra_holds.append(buyer_reason)

    invoice_date = reading.invoice_date if reading else None
    due_date = reading.due_date if reading else None
    invoice_number = reading.invoice_number if reading else None
    is_credit = bool(reading.is_credit_note) if reading else False
    desc_parts = [
        reading.item_text if reading and reading.item_text else "",
        mail_doc.subject or "",
        mail_doc.filename or "",
    ]
    line_desc = " ".join(p.strip() for p in desc_parts if p and p.strip())[:255] or supplier_name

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
        verify_printed_vat=bool(reading is not None and reading.vat_amount is not None),
        extra_hold_reasons=extra_holds,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
    )


async def preview_incoming_batch(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    source_kind: AutopostSourceKind | None = None,
    include_email: bool = True,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
) -> AutopostPreviewBatch:
    """Preview coding & hold reasons for all unbooked Mottatt items (works even when off)."""
    settings = await get_settings(db, company=company)
    rules = await list_rules(db, company=company, active_only=True)
    valid_accounts, valid_tax_codes, active_dim_ids = await _load_valid_purchase_accounts_and_tax(
        db, company
    )

    items: list[IncomingEvaluation] = []
    if source_kind in (None, AutopostSourceKind.EHF):
        ehf_docs = list(
            await db.scalars(
                select(PeppolIncomingDocument)
                .where(
                    PeppolIncomingDocument.company_id == company.id,
                    PeppolIncomingDocument.status == IncomingStatus.NY,
                )
                .order_by(
                    PeppolIncomingDocument.received_at.desc(),
                    PeppolIncomingDocument.id.desc(),
                )
                .limit(100)
            )
        )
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
                )
            )

    if include_email and source_kind in (None, AutopostSourceKind.EPOST):
        mail_docs = list(
            await db.scalars(
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.status == MailDocumentStatus.NY,
                )
                .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
                .limit(100)
            )
        )
        if mail_docs:
            member_emails = await mottak_service.verified_member_emails(db, company_id=company.id)
            if getattr(company, "is_test", False):
                allowed_senders: list[str] = []
            else:
                inbox = await mottak_service.ensure_inbox_address(db, company=company)
                allowed_senders = mottak_service.parse_allowed_senders(inbox.allowed_senders_json)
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
