"""Target descriptions for year-end, MVA import, tax, opening, farm, and accrual approval cards.

Split out of :mod:`myntos.auth._approval_targets_body` so both modules stay
concise and well below the file-size cap while rendering clear Norwegian
Bokmål summaries on ``/godkjenning/`` without em dashes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth._approval_fingerprints_body import (
    coerce_body_bool,
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.auth._approval_fingerprints_ops_payroll import parse_body_date, parse_body_decimal
from myntos.auth._approval_fingerprints_ops_year import _extract_uploaded_file_bytes
from myntos.auth._approval_targets_booking import describe_booking_and_ledger_targets
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.arsoppgjor import opening as arsoppgjor_opening
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank.payment_models import BankConnectedAccount, BankConsent, OcrFileFormat
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.ledger import cashflow_import
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow_import.parsing import _extract_rows_with_numbers
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount, Party
from myntos.domain.lonn.models import Employee, PayrollSettings
from myntos.domain.mva import altinn_import as mva_altinn_import
from myntos.skattemelding.models import SkattemeldingAttachment

Describe = Callable[[AsyncSession, Company, str, int], Awaitable[str]]


async def describe_skattemelding_filing_with_attachments(
    db: AsyncSession, company: Company, year: int
) -> str:
    """Describe a skattemelding filing together with all queued PDF attachments for ``year``."""
    filenames = list(
        await db.scalars(
            select(SkattemeldingAttachment.filename)
            .where(
                SkattemeldingAttachment.company_id == company.id,
                SkattemeldingAttachment.year == year,
            )
            .order_by(SkattemeldingAttachment.id.asc())
        )
    )
    if not filenames:
        return f"Skattemeldingen for {year}"
    shown = ", ".join(filenames[:3])
    more = f" og {len(filenames) - 3} flere" if len(filenames) > 3 else ""
    return f"Skattemeldingen for {year} (med {len(filenames)} vedlegg: {shown}{more})"


def _form_field_last(form: str | None, name: str) -> Any:
    """Return the last value for multipart field ``name`` from ``AgentApproval.form`` JSON."""
    if not form:
        return None
    try:
        parsed = json.loads(form)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    vals = parsed.get(name)
    if isinstance(vals, list):
        return vals[-1] if vals else None
    return vals


def _form_field_bool(form: str | None, name: str) -> bool:
    """Parse a boolean multipart form field from ``AgentApproval.form`` JSON."""
    return bool(coerce_body_bool(_form_field_last(form, name)))


async def describe_year_and_ops_body_targets(
    db: AsyncSession,
    company: Company,
    normalized: str,
    parsed: dict[str, Any],
    *,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    describe_sales_document: Describe | None = None,
    describe_supplier_invoice: Describe | None = None,
    describe_incoming_mail: Describe | None = None,
    missing_error_cls: type[Exception] = LookupError,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    """Describe year-end, MVA import, tax, opening, farm, accrual, and settlement bodies."""
    if normalized.endswith("/flere-fakturaer") and "/bank/linjer/" in normalized:
        lines: list[str] = []
        raw_cust = parsed.get("allocations")
        if isinstance(raw_cust, list) and describe_sales_document is not None:
            for entry in raw_cust[:10]:
                if not isinstance(entry, dict):
                    continue
                doc_pk = coerce_body_positive_int(entry.get("document_id"))
                if doc_pk is None:
                    continue
                try:
                    lines.append(await describe_sales_document(db, company, "/faktura/", doc_pk))
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    lines.append("Fakturaen finnes ikke i regnskapet")
            if len(raw_cust) > 10:
                lines.append(f"og {len(raw_cust) - 10} flere kundefakturaer")
        raw_supp = parsed.get("supplier_allocations")
        if isinstance(raw_supp, list) and describe_supplier_invoice is not None:
            for entry in raw_supp[:10]:
                if not isinstance(entry, dict):
                    continue
                inv_pk = coerce_body_positive_int(entry.get("supplier_invoice_id"))
                if inv_pk is None:
                    continue
                try:
                    lines.append(
                        await describe_supplier_invoice(
                            db, company, "/leverandorfakturaer/", inv_pk
                        )
                    )
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    lines.append("Leverandørfakturaen finnes ikke i regnskapet")
            if len(raw_supp) > 10:
                lines.append(f"og {len(raw_supp) - 10} flere leverandørfakturaer")
        return lines

    if normalized.endswith("/avregn") and (
        "/leverandorfakturaer/" in normalized or "/leverandorfaktura/forskudd/" in normalized
    ):
        inv_pk = coerce_body_positive_int(parsed.get("supplier_invoice_id"))
        if inv_pk is None or describe_supplier_invoice is None:
            return []
        try:
            desc = await describe_supplier_invoice(db, company, "/leverandorfakturaer/", inv_pk)
            return [f"Avregnes mot: {desc}"]
        except Exception as exc:
            if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                raise
            return ["Avregnes mot: Leverandørfakturaen finnes ikke i regnskapet"]

    if normalized.endswith("/bokfor") and (
        "/mottak/epost/" in normalized or "/peppol/innkommende/" in normalized
    ):
        extra_lines: list[str] = []
        raw_extra = parsed.get("extra_mail_ids")
        if isinstance(raw_extra, list) and raw_extra and describe_incoming_mail is not None:
            for raw_id in raw_extra[:10]:
                mail_pk = coerce_body_positive_int(raw_id)
                if mail_pk is None:
                    continue
                try:
                    desc = await describe_incoming_mail(db, company, "/mottak/epost/", mail_pk)
                    extra_lines.append(f"Tilleggsvedlegg: {desc}")
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    extra_lines.append("Tilleggsvedlegg: E-postvedlegget finnes ikke i regnskapet")
            if len(raw_extra) > 10:
                extra_lines.append(f"og {len(raw_extra) - 10} flere tilleggsvedlegg")
        return extra_lines + await describe_booking_and_ledger_targets(
            db, company, normalized, parsed, form=form
        )
    if normalized.endswith("/lonn/skattekort/hent"):
        year = coerce_body_int(parsed.get("year"))
        year_part = f" for {year}" if year is not None else ""
        raw_emp_ids = parsed.get("employee_ids")
        if isinstance(raw_emp_ids, list) and raw_emp_ids:
            req_ids: list[int] = []
            seen_ids: set[int] = set()
            for raw_id in raw_emp_ids:
                emp_pk = coerce_body_positive_int(raw_id)
                if emp_pk is not None and emp_pk not in seen_ids:
                    seen_ids.add(emp_pk)
                    req_ids.append(emp_pk)
            if req_ids:
                emps = list(
                    await db.scalars(
                        select(Employee)
                        .where(Employee.company_id == company.id, Employee.id.in_(req_ids))
                        .order_by(Employee.id.asc())
                    )
                )
                names = [e.full_name for e in emps[:5]]
                more = f" og {len(emps) - 5} flere" if len(emps) > 5 else ""
                missing = len(req_ids) - len(emps)
                miss_note = f", {missing} ikke funnet" if missing > 0 else ""
                if names:
                    return [
                        f"Skattekort fra Skatteetaten{year_part} for {len(emps)} valgte "
                        f"ansatte ({', '.join(names)}{more}{miss_note})"
                    ]
                return [
                    f"Skattekort fra Skatteetaten{year_part} ({len(req_ids)} valgte "
                    "ansatte ikke funnet i selskapet)"
                ]
        active_count = len(
            list(
                await db.scalars(
                    select(Employee.id).where(
                        Employee.company_id == company.id, Employee.is_active.is_(True)
                    )
                )
            )
        )
        return [f"Skattekort fra Skatteetaten{year_part} ({active_count} aktive ansatte)"]

    if normalized.endswith("/bankkobling/valuta/valider"):
        out_lines: list[str] = []
        raw_item = parsed.get("item")
        if isinstance(raw_item, dict):
            creditor = str(raw_item.get("creditor_name") or "").strip() or "ukjent mottaker"
            currency = str(raw_item.get("currency") or "").strip().upper() or "valuta"
            amt = parse_body_decimal(raw_item.get("amount"))
            amt_part = f"{amt:.2f} {currency}" if amt is not None else currency
            country = str(raw_item.get("creditor_country") or "").strip().upper()
            country_part = f", {country}" if country else ""
            out_lines.append(f"Utenlandsbetaling til {creditor} ({amt_part}{country_part})")
        else:
            out_lines.append("Validering av utenlandsbetaling mot bankkobling")
        conn_id = coerce_body_positive_int(parsed.get("connected_account_id"))
        if conn_id is not None:
            acct = await db.scalar(
                select(BankConnectedAccount).where(
                    BankConnectedAccount.id == conn_id,
                    BankConnectedAccount.company_id == company.id,
                )
            )
            if acct is not None:
                acct_label = acct.name or acct.iban or acct.bban or f"#{acct.id}"
                out_lines.append(f"Tilkoblet bankkonto: {acct_label}")
            else:
                out_lines.append("Tilkoblet bankkonto finnes ikke i regnskapet")
        consent_id = coerce_body_positive_int(parsed.get("consent_id"))
        if consent_id is not None:
            consent = await db.scalar(
                select(BankConsent).where(
                    BankConsent.id == consent_id,
                    BankConsent.company_id == company.id,
                )
            )
            if consent is not None:
                bank_label = consent.bank_name or consent.bic or consent.provider
                out_lines.append(f"Banksamtykke: {bank_label} (status {consent.status})")
            else:
                out_lines.append("Banksamtykket finnes ikke i regnskapet")
        return out_lines

    if normalized.endswith("/bankkobling/samtykke"):
        provider = str(parsed.get("provider") or "ztl").strip().upper() or "ZTL"
        valid_days = coerce_body_int(parsed.get("valid_days")) or 180
        bic = str(parsed.get("bic") or "").strip().upper()
        usage = str(parsed.get("usage") or "BUSINESS").strip().upper()
        country = str(parsed.get("country_code") or "NO").strip().upper()
        consent_details: list[str] = [provider, f"{valid_days} dager"]
        if bic:
            consent_details.append(f"BIC {bic}")
        if country and country != "NO":
            consent_details.append(country)
        if usage == "PRIVATE":
            consent_details.append("privat bruk")
        consent_lines = [f"Open Banking-samtykke ({', '.join(consent_details)})"]
        bank_account_id = coerce_body_positive_int(parsed.get("bank_account_id"))
        if bank_account_id is not None:
            ba = await db.scalar(
                select(CompanyBankAccount).where(
                    CompanyBankAccount.id == bank_account_id,
                    CompanyBankAccount.company_id == company.id,
                )
            )
            if ba is not None:
                consent_lines.append(f"Bankkonto: {format_bank_account(ba.account)}")
            else:
                consent_lines.append("Bankkontoen finnes ikke i regnskapet")
        return consent_lines

    if normalized.endswith("/mva/hent-fra-altinn"):
        year = coerce_body_int(parsed.get("year"))
        if year is None:
            return []
        naering = parsed.get("naering")
        cat = " (primærnæring)" if naering == "primaernaering" else ""
        raw_dry = parsed.get("dry_run")
        is_dry = True if raw_dry is None else bool(coerce_body_bool(raw_dry))
        book = bool(coerce_body_bool(parsed.get("book_settlement")))
        if is_dry:
            note = "forhåndsvisning"
        elif book:
            note = "merker leverte terminer og bokfører mva-oppgjør"
        else:
            note = "merker leverte terminer"
        return [f"Henting av MVA-meldinger fra Altinn for {year}{cat} ({note})"]

    if normalized.endswith("/mva/importer-xml"):
        qs = parse_qs(query or "", keep_blank_values=True)
        raw_dry = qs.get("dry_run", [None])[-1]
        is_dry = True if raw_dry is None else bool(coerce_body_bool(raw_dry))
        book = bool(coerce_body_bool(qs.get("book_settlement", [None])[-1]))
        raw_xml = _extract_uploaded_file_bytes(files, field_name="file")
        period_note = ""
        if raw_xml is not None:
            try:
                parsed_xml = mva_altinn_import.parse_mva_melding_xml(
                    raw_xml, expected_orgnr=company.orgnr
                )
                period_note = f" for termin {parsed_xml.termin} i {parsed_xml.year}"
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
        mode_note = (
            "forhåndsvisning"
            if is_dry
            else ("bokfører mva-oppgjør" if book else "sendt fra annet program")
        )
        return [f"Import av MVA-melding (XML){period_note} ({mode_note})"]

    if normalized.endswith("/arsavslutning"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Årsavslutning for regnskapsåret {aar}"]
        return []

    if normalized.endswith("/arsavslutning/gjenapning"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Gjenåpning av regnskapsåret {aar}"]
        return []

    if normalized.endswith("/arsavslutning/opplosning"):
        siste_dag = parse_body_date(parsed.get("siste_dag"))
        if siste_dag is not None:
            return [f"Avslutning av regnskapet ved oppløsning per {siste_dag:%d.%m.%Y}"]
        return ["Avslutning av regnskapet ved oppløsning"]

    if normalized.endswith("/arsavslutning/opplosning/angre"):
        if company.wound_up_on is not None:
            return [f"Angring av oppløsningsdato ({company.wound_up_on:%d.%m.%Y})"]
        return ["Angring av oppløsningsdato"]

    if normalized.endswith("/leverandorfaktura/valutavurdering"):
        as_of = parse_body_date(parsed.get("as_of_date"))
        if as_of is not None:
            return [f"Valutavurdering per {as_of:%d.%m.%Y}"]
        return []

    if normalized.endswith("/avstemming/skatteoppgjor"):
        income_year = coerce_body_int(parsed.get("income_year"))
        settle_date = parse_body_date(parsed.get("settlement_date"))
        if income_year is not None:
            date_part = f" per {settle_date:%d.%m.%Y}" if settle_date is not None else ""
            return [f"Skatteoppgjør for inntektsåret {income_year}{date_part}"]
        return []

    if normalized.endswith("/inngaende-balanse/reversering"):
        try:
            st = await arsoppgjor_opening.state(db, company=company)
            if st.standing is not None and st.standing.voucher_no:
                return [f"Reversering av inngående balanse (bilag {st.standing.voucher_no})"]
        except Exception as exc:
            if not is_handled_error(exc):
                raise
        return ["Reversering av inngående balanse"]

    if normalized.endswith(("/inngaende-balanse", "/inngaende-balanse/csv")):
        is_csv = normalized.endswith("/inngaende-balanse/csv")
        korriger = (
            _form_field_bool(form, "korriger")
            if is_csv
            else bool(coerce_body_bool(parsed.get("korriger")))
        )
        prefix = "Import av inngående balanse fra fil" if is_csv else "Inngående balanse"
        if korriger:
            try:
                st = await arsoppgjor_opening.state(db, company=company)
                if st.standing is not None and st.standing.voucher_no:
                    return [f"{prefix} (erstatter bilag {st.standing.voucher_no})"]
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
            return [f"{prefix} (erstatter eksisterende)"]
        return [prefix]

    if normalized.endswith("/landbruk/telling/reversering"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Tilbaketrekking av buskap- og varelagerstelling for {aar}"]
        return []

    if normalized.endswith("/landbruk/uttak/reversering"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Tilbaketrekking av private uttak for {aar}"]
        return []

    if normalized.endswith("/landbruk/telling"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is None:
            return []
        korriger = bool(coerce_body_bool(parsed.get("korriger")))
        suffix = " (erstatter eksisterende)" if korriger else ""
        return [f"Telling av buskap og varelager for {aar}{suffix}"]

    if normalized.endswith("/landbruk/uttak"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is None:
            return []
        korriger = bool(coerce_body_bool(parsed.get("korriger")))
        suffix = " (erstatter eksisterende)" if korriger else ""
        return [f"Private uttak for {aar}{suffix}"]

    if normalized.endswith("/periodisering"):
        raw_desc = parsed.get("description")
        label = raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else "ny plan"
        amount = parse_body_decimal(parsed.get("total_amount"))
        months = coerce_body_int(parsed.get("months"))
        due = bool(coerce_body_bool(parsed.get("bokfor_forfalte")))
        details: list[str] = []
        if amount is not None:
            details.append(f"{_kroner(amount)} kr")
        if months is not None:
            details.append(f"{months} måneder")
        if due:
            details.append("bokfører forfalte")
        detail_str = f" ({', '.join(details)})" if details else ""
        return [f"Periodiseringsplan «{label}»{detail_str}"]

    if normalized.endswith("/lonn/nav-refusjon"):
        emp_id = coerce_body_positive_int(parsed.get("employee_id"))
        kind = parsed.get("kind")
        kind_part = f" ({kind.strip()})" if isinstance(kind, str) and kind.strip() else ""
        if emp_id is not None:
            emp_name = await db.scalar(
                select(Employee.full_name).where(
                    Employee.id == emp_id, Employee.company_id == company.id
                )
            )
            who = emp_name or f"ansatt #{emp_id}"
            return [f"NAV-refusjonskrav{kind_part} for {who}"]
        return [f"NAV-refusjonskrav{kind_part}"]

    if normalized.endswith("/mva/registrering/tilbakegaaende"):
        occurred = parse_body_date(parsed.get("occurred_on"))
        raw_items = parsed.get("items")
        count = len(raw_items) if isinstance(raw_items, list) else 0
        date_part = f" per {occurred:%d.%m.%Y}" if occurred is not None else ""
        if count:
            noun = "post" if count == 1 else "poster"
            return [f"Tilbakegående avgiftsoppgjør{date_part} ({count} {noun})"]
        return [f"Tilbakegående avgiftsoppgjør{date_part}"]

    if normalized.endswith(("/fravaer/nav/forespoersler/hent", "/fravaer/nav/sykmeldinger/hent")):
        underenhet_raw = await db.scalar(
            select(PayrollSettings.underenhet_orgnr).where(PayrollSettings.company_id == company.id)
        )
        effective_orgnr = (underenhet_raw or "").strip() or (company.orgnr or "").strip()
        is_forespoersler = normalized.endswith("/fravaer/nav/forespoersler/hent")
        nav_details: list[str] = []
        if effective_orgnr:
            nav_details.append(f"virksomhet {effective_orgnr}")
        if is_forespoersler and isinstance(parsed.get("api_families"), list):
            fams = [str(f).strip().lower() for f in parsed["api_families"] if str(f).strip()]
            if fams:
                nav_details.append(", ".join(fams))
        fom = parse_body_date(parsed.get("fom"))
        tom = parse_body_date(parsed.get("tom"))
        if fom is not None and tom is not None:
            nav_details.append(f"{fom:%d.%m.%Y} til {tom:%d.%m.%Y}")
        elif fom is not None:
            nav_details.append(f"fra {fom:%d.%m.%Y}")
        elif tom is not None:
            nav_details.append(f"til {tom:%d.%m.%Y}")
        suffix = f" ({', '.join(nav_details)})" if nav_details else ""
        heading = "NAV-forespørsler om inntektsmelding" if is_forespoersler else "NAV-sykmeldinger"
        return [f"{heading}{suffix}"]

    if normalized.endswith("/skattemelding/hent-fjoraret"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Fjorårets skattemelding ({aar - 1}) fra Skatteetaten til {aar}"]
        return ["Fjorårets skattemelding fra Skatteetaten"]

    if normalized.endswith("/aksjonaer/prefill"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Fjorårets aksjonærregisteroppgave (RF-1086) for {aar} fra Skatteetaten"]
        return ["Fjorårets aksjonærregisteroppgave (RF-1086) fra Skatteetaten"]

    if normalized.endswith("/amelding/avstemming/hent"):
        year = coerce_body_int(parsed.get("year"))
        m_from = coerce_body_int(parsed.get("month_from"))
        m_to = coerce_body_int(parsed.get("month_to"))
        eff_from = 1 if m_from is None else m_from
        eff_to = 12 if m_to is None else m_to
        if year is not None:
            return [
                f"Avstemmingsrapport (A07) fra Skatteetaten for {year} "
                f"(måned {eff_from} til {eff_to})"
            ]
        return ["Avstemmingsrapport (A07) fra Skatteetaten"]

    if normalized.endswith("/amelding/import-a07/hent"):
        year = coerce_body_int(parsed.get("year"))
        m_from = coerce_body_int(parsed.get("month_from"))
        m_to = coerce_body_int(parsed.get("month_to"))
        eff_from = 1 if m_from is None else m_from
        eff_to = 12 if m_to is None else m_to
        raw_dry = parsed.get("dry_run")
        is_dry = True if raw_dry is None else bool(coerce_body_bool(raw_dry))
        mode = "forhåndsvisning" if is_dry else "importerer ansatte og arbeidsforhold"
        if year is not None:
            return [
                f"A07-import fra Skatteetaten for {year} (måned {eff_from} til {eff_to}, {mode})"
            ]
        return [f"A07-import fra Skatteetaten ({mode})"]

    if normalized.endswith("/utvidet/toll/hent-fra-altinn"):
        year = coerce_body_int(parsed.get("year"))
        fom = parse_body_date(parsed.get("from_date"))
        tom = parse_body_date(parsed.get("to_date"))
        raw_dry = parsed.get("dry_run")
        is_dry = True if raw_dry is None else bool(coerce_body_bool(raw_dry))
        mode = "forhåndsvisning" if is_dry else "importerer nye deklarasjoner"
        toll_details: list[str] = []
        if fom is not None and tom is not None:
            toll_details.append(f"{fom:%d.%m.%Y} til {tom:%d.%m.%Y}")
        elif fom is not None:
            toll_details.append(f"fra {fom:%d.%m.%Y}")
        elif tom is not None:
            toll_details.append(f"til {tom:%d.%m.%Y}")
        elif year is not None:
            toll_details.append(f"år {year}")
        toll_details.append(mode)
        return [f"Tolldeklarasjoner (TVINN) fra Altinn og Tolletaten ({', '.join(toll_details)})"]

    if normalized.endswith("/bank/kontoutskrifter"):
        from myntos.domain.bank import camt

        raw_xml = _extract_uploaded_file_bytes(files, field_name="file")
        if raw_xml is not None:
            try:
                parsed_camt = camt.parse(raw_xml)
                accts = ", ".join(
                    dict.fromkeys(
                        format_bank_account(s.account_number) for s in parsed_camt.statements
                    )
                )
                line_count = sum(len(s.entries) for s in parsed_camt.statements)
                line_word = "linje" if line_count == 1 else "linjer"
                if parsed_camt.statements:
                    start = min(s.from_date for s in parsed_camt.statements)
                    end = max(s.to_date for s in parsed_camt.statements)
                    return [
                        f"Kontoutskrift (camt.053) for {accts}, "
                        f"{start:%d.%m.%Y} til {end:%d.%m.%Y} ({line_count} {line_word})"
                    ]
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
        return ["Kontoutskrift (camt.053)"]

    if normalized.endswith(("/bank/kontoutskrifter/csv", "/bank/pdf")):
        kind_label = (
            "Kontoutskrift (CSV)"
            if normalized.endswith("/bank/kontoutskrifter/csv")
            else "Kontoutskrift (PDF)"
        )
        ba_id = coerce_body_positive_int(_form_field_last(form, "bank_account_id"))
        if ba_id is not None:
            ba = await db.scalar(
                select(CompanyBankAccount).where(
                    CompanyBankAccount.id == ba_id,
                    CompanyBankAccount.company_id == company.id,
                )
            )
            if ba is not None:
                label_part = f" ({ba.label})" if ba.label else ""
                return [
                    f"{kind_label} til bankkonto {format_bank_account(ba.account)}"
                    f"{label_part}, hovedbokskonto {ba.effective_ledger_account}"
                ]
            return [f"{kind_label}: bankkontoen finnes ikke i regnskapet"]
        return [f"{kind_label} (konto leses fra filen)"]

    if normalized.endswith("/amelding/import-a07/fil"):
        qs = parse_qs(query or "", keep_blank_values=True)
        year = coerce_body_int(qs.get("year", [None])[-1])
        m_from = coerce_body_int(qs.get("month_from", [None])[-1])
        m_to = coerce_body_int(qs.get("month_to", [None])[-1])
        raw_dry = qs.get("dry_run", [None])[-1]
        is_dry = True if raw_dry is None else bool(coerce_body_bool(raw_dry))
        mode = "forhåndsvisning" if is_dry else "importerer ansatte og arbeidsforhold"
        if year is not None:
            eff_from = 1 if m_from is None else m_from
            eff_to = 12 if m_to is None else m_to
            return [f"A07-import fra fil for {year} (måned {eff_from} til {eff_to}, {mode})"]
        return [f"A07-import fra fil ({mode})"]

    if normalized.endswith("/verdipapirer/csv/importer"):
        raw_rows = parsed.get("rows")
        included = (
            [
                r
                for r in raw_rows
                if isinstance(r, dict) and coerce_body_bool(r.get("include")) is not False
            ]
            if isinstance(raw_rows, list)
            else []
        )
        if not included:
            return ["Verdipapirimport fra CSV"]
        counts: dict[str, int] = {}
        sec_names: list[str] = []
        seen_names: set[str] = set()
        for row in included:
            ev_kind = str(row.get("event_kind") or "").strip().lower()
            if ev_kind:
                counts[ev_kind] = counts.get(ev_kind, 0) + 1
            sec_label = str(row.get("security_name") or row.get("isin") or "").strip()
            if sec_label and sec_label not in seen_names:
                seen_names.add(sec_label)
                sec_names.append(sec_label)
        kind_labels = {"kjop": "kjøp", "salg": "salg", "utbytte": "utbytte"}
        parts = [f"{cnt} {kind_labels.get(k, k)}" for k, cnt in sorted(counts.items())]
        noun = "transaksjon" if len(included) == 1 else "transaksjoner"
        summary = f"Verdipapirimport fra CSV: {len(included)} {noun}"
        if parts:
            summary += f" ({', '.join(parts)})"
        if sec_names:
            shown = ", ".join(sec_names[:5])
            more = f" og {len(sec_names) - 5} flere" if len(sec_names) > 5 else ""
            summary += f": {shown}{more}"
        csv_details: list[str] = []
        raw_cash = parsed.get("cash_account_code")
        if isinstance(raw_cash, str) and raw_cash.strip():
            csv_details.append(f"kassekonto {raw_cash.strip()}")
        if coerce_body_bool(parsed.get("create_missing_securities")):
            csv_details.append("oppretter manglende verdipapirer")
        if csv_details:
            summary += f" ({', '.join(csv_details)})"
        return [summary]

    if normalized.endswith("/mottak/godkjente-avsendere"):
        from myntos.domain.mottak import address as mottak_address
        from myntos.domain.mottak import spam as mottak_spam
        from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus

        raw_sender = str(parsed.get("sender") or "").strip()
        try:
            rule = mottak_address.normalise_allowed_sender(raw_sender) if raw_sender else ""
        except Exception:
            rule = raw_sender.lower()
        raw_move = parsed.get("move_spam_to_inbox")
        move_spam = True if raw_move is None else bool(coerce_body_bool(raw_move))
        sender_label = rule or raw_sender or "ukjent avsender"
        if not move_spam:
            return [f"Godkjent avsender i Innboks: {sender_label} (uten å hente fra Søppelpost)"]
        spam_count = 0
        if rule:
            cands = await db.scalars(
                select(IncomingMailDocument).where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.status == MailDocumentStatus.SPAM,
                )
            )
            spam_count = sum(
                1
                for d in cands
                if mottak_spam._has_verified_sender_auth(d)
                and mottak_address.sender_matches_allowlist(d.sender_email, [rule])
            )
        if spam_count > 0:
            mail_word = "e-post" if spam_count == 1 else "e-poster"
            return [
                f"Godkjent avsender i Innboks: {sender_label} "
                f"(henter {spam_count} {mail_word} fra Søppelpost)"
            ]
        return [f"Godkjent avsender i Innboks: {sender_label}"]

    if normalized.endswith("/mottak/masseimport"):
        raw_enabled = parsed.get("enabled")
        enabled = True if raw_enabled is None else bool(coerce_body_bool(raw_enabled))
        hours = coerce_body_int(parsed.get("hours"))
        eff_hours = 24 if hours is None else hours
        if enabled:
            hour_word = "time" if eff_hours == 1 else "timer"
            return [f"Masseimport i Innboks: slå på uten timegrense i {eff_hours} {hour_word}"]
        return ["Masseimport i Innboks: slå av"]

    if normalized.endswith("/faste-fakturaer/oppsett"):
        setup_parts: list[str] = []
        raw_email = str(parsed.get("email") or "").strip()
        if raw_email:
            setup_parts.append(f"svaradresse {raw_email}")
        raw_bcc = str(parsed.get("invoice_bcc_email") or "").strip()
        if raw_bcc:
            setup_parts.append(f"blindkopi {raw_bcc}")
        raw_ch = str(parsed.get("recurring_default_channel") or "").strip()
        if raw_ch:
            setup_parts.append(f"kanal {raw_ch}")
        detail = f" ({', '.join(setup_parts)})" if setup_parts else ""
        return [f"Oppsett for faste fakturaer{detail}"]

    if normalized.endswith(("/faktura/nummerserie", "/utvidet/migrering/faktura-startnummer")):
        from myntos.core.clock import oslo_today
        from myntos.domain.faktura import service as faktura_service

        series = await faktura_service.get_number_series(db, company=company, today=oslo_today())
        if normalized.endswith("/faktura-startnummer"):
            start_no = coerce_body_int(parsed.get("start_number"))
            if start_no is not None:
                return [
                    f"Fakturanummerering: neste nummer endres fra {series.next_document_number} "
                    f"til {start_no}"
                ]
        return [f"Fakturanummerering (neste nummer nå: {series.next_document_number})"]

    if normalized.endswith("/saft/bilag"):
        til_date = parse_body_date(_form_field_last(form, "til"))
        if til_date is not None:
            return [f"SAF-T bilagsimport til IMPORT-journalen (til og med {til_date:%d.%m.%Y})"]
        return ["SAF-T bilagsimport til IMPORT-journalen"]

    if normalized.endswith("/utvidet/migrering/bilag-zip"):
        qs = parse_qs(query or "", keep_blank_values=True)
        is_dry = bool(coerce_body_bool(qs.get("dry_run", [None])[-1]))
        sw = (qs.get("software", [None])[-1] or "").strip()
        sw_part = f" fra {sw}" if sw else ""
        mode = "forhåndsvisning" if is_dry else "arkiverer og kobler til bilag"
        return [f"Import av bilagsvedlegg fra ZIP{sw_part} ({mode})"]

    if normalized.endswith("/utvidet/migrering/fakturaer-csv"):
        qs = parse_qs(query or "", keep_blank_values=True)
        is_dry = bool(coerce_body_bool(qs.get("dry_run", [None])[-1]))
        raw_mode = (qs.get("mode", ["utkast"])[-1] or "utkast").strip().lower()
        reg_pay = bool(coerce_body_bool(qs.get("register_payments", [None])[-1]))
        if is_dry:
            mode_note = "forhåndsvisning"
        elif raw_mode == "utstedt":
            mode_note = (
                "utsteder fakturaer og bokfører betalinger" if reg_pay else "utsteder fakturaer"
            )
        else:
            mode_note = "oppretter fakturautkast"
        return [f"Import av salgsfakturaer fra CSV/Excel ({mode_note})"]

    if normalized.endswith("/utvidet/migrering/utgifter-csv"):
        qs = parse_qs(query or "", keep_blank_values=True)
        is_dry = bool(coerce_body_bool(qs.get("dry_run", [None])[-1]))
        raw_st = (qs.get("default_status", ["betalt"])[-1] or "betalt").strip().lower()
        if is_dry:
            mode_note = "forhåndsvisning"
        elif raw_st == "ubetalt":
            mode_note = "standard ubetalt på leverandørgjeld (2400)"
        else:
            mode_note = "standard betalt over bank/kasse"
        return [f"Import av utgifter og leverandørfakturaer fra CSV/Excel ({mode_note})"]

    if normalized.endswith("/cashflow/import"):
        qs = parse_qs(query or "", keep_blank_values=True)
        raw_cmp = qs.get("create_missing_parties", [None])[-1]
        create_missing = True if raw_cmp is None else bool(coerce_body_bool(raw_cmp))
        raw_file = _extract_uploaded_file_bytes(files, field_name="file")
        cf_parts: list[str] = []
        if raw_file is not None and len(raw_file) <= cashflow_import.MAX_IMPORT_BYTES:
            try:
                _, extracted = await asyncio.to_thread(_extract_rows_with_numbers, raw_file)
                row_word = "rad" if len(extracted) == 1 else "rader"
                cf_parts.append(f"{len(extracted)} {row_word}")
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
        if create_missing:
            cf_parts.append("oppretter manglende parter")
        detail = f" ({', '.join(cf_parts)})" if cf_parts else ""
        return [f"Import av betalinger fra Excel/CSV{detail}"]

    if normalized.endswith("/cashflow/import/rader"):
        raw_rows = parsed.get("rows")
        if not isinstance(raw_rows, list) or not raw_rows:
            return []
        raw_cmp = parsed.get("create_missing_parties")
        create_missing = True if raw_cmp is None else bool(coerce_body_bool(raw_cmp))
        row_total = Decimal("0.00")
        has_amt = False
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            amt = parse_body_decimal(item.get("gross_amount"))
            if amt is not None:
                row_total += amt
                has_amt = True
        row_details: list[str] = []
        if has_amt:
            row_details.append(f"totalt {_kroner(row_total)} kr")
        if create_missing:
            row_details.append("oppretter manglende parter")
        noun = "gjennomgått betaling" if len(raw_rows) == 1 else "gjennomgåtte betalinger"
        detail = f" ({', '.join(row_details)})" if row_details else ""
        return [f"Import av {len(raw_rows)} {noun}{detail}"]

    if normalized.endswith("/leverandorfakturaer"):
        party_pk = coerce_body_positive_int(parsed.get("party_id"))
        if party_pk is None:
            return []
        party_name = await db.scalar(
            select(Party.name).where(Party.id == party_pk, Party.company_id == company.id)
        )
        is_credit = bool(coerce_body_bool(parsed.get("is_credit_note")))
        doc_label = "Leverandørkreditnota" if is_credit else "Leverandørfaktura"
        inv_no = str(parsed.get("invoice_number") or "").strip()
        inv_part = f" {inv_no}" if inv_no else ""
        ccy = str(parsed.get("currency") or "NOK").strip().upper() or "NOK"
        gross: Decimal | None = parse_body_decimal(parsed.get("gross_amount"))
        if gross is None and isinstance(parsed.get("lines"), list):
            line_sum = Decimal("0.00")
            any_line = False
            for ln in parsed["lines"]:
                if isinstance(ln, dict):
                    la = parse_body_decimal(ln.get("gross_amount"))
                    if la is not None:
                        line_sum += la
                        any_line = True
            if any_line:
                gross = line_sum
        amt_part = ""
        if gross is not None:
            amt_str = f"{_kroner(gross)} kr" if ccy == "NOK" else f"{_kroner(gross)} {ccy}"
            amt_part = f" ({amt_str})"
        if party_name is None:
            return [f"{doc_label}{inv_part}{amt_part} (leverandøren finnes ikke i regnskapet)"]
        return [f"{doc_label}{inv_part} fra {party_name}{amt_part}"]

    if normalized.endswith("/leverandorfaktura/forskudd"):
        party_pk = coerce_body_positive_int(parsed.get("party_id"))
        if party_pk is None:
            return []
        party_name = await db.scalar(
            select(Party.name).where(Party.id == party_pk, Party.company_id == company.id)
        )
        amt = parse_body_decimal(parsed.get("amount"))
        prep_acct = str(parsed.get("prepayment_account_code") or "1480").strip() or "1480"
        forsk_parts: list[str] = []
        if amt is not None:
            forsk_parts.append(f"{_kroner(amt)} kr")
        forsk_parts.append(f"konto {prep_acct}")
        detail = f" ({', '.join(forsk_parts)})"
        if party_name is None:
            return [f"Forskuddsbetaling{detail} (leverandøren finnes ikke i regnskapet)"]
        return [f"Forskuddsbetaling til {party_name}{detail}"]

    if normalized.endswith("/autopost/regler"):
        if not parsed:
            return []
        matchers: list[str] = []
        for field_name, prefix in (
            ("supplier_name_contains", "«{}»"),
            ("supplier_orgnr", "org.nr. {}"),
            ("line_keyword", "linje «{}»"),
        ):
            val = str(parsed.get(field_name) or "").strip()
            if val:
                matchers.append(prefix.format(val))
        who = ", ".join(matchers) if matchers else "innkommende bilag"
        acct_no = str(parsed.get("account_number") or "").strip()
        tax_code = str(parsed.get("tax_code") or "").strip()
        acct_desc: str | None = None
        if acct_no:
            acct_desc = await db.scalar(
                select(Account.description).where(
                    Account.company_id == company.id, Account.account_number == acct_no
                )
            )
        acct_part = (
            f"konto {acct_no} ({acct_desc})"
            if acct_no and acct_desc
            else (f"konto {acct_no}" if acct_no else "ukjent konto")
        )
        rule_parts = [acct_part]
        if tax_code:
            rule_parts.append(f"mva-kode {tax_code}")
        max_amt = parse_body_decimal(parsed.get("max_amount_nok"))
        if max_amt is not None:
            rule_parts.append(f"maks {_kroner(max_amt)} kr")
        return [f"Konteringsregel for {who}: {', '.join(rule_parts)}"]

    if normalized.endswith("/betalinger/ocr/importer"):
        raw_ocr = _extract_uploaded_file_bytes(files, field_name="file")
        if raw_ocr is not None and len(raw_ocr) <= MAX_ATTACHMENT_BYTES:
            try:
                parsed_ocr = await asyncio.to_thread(ocr_service.parse_ocr_file, raw_ocr)
                fmt_label = (
                    "camt.054" if parsed_ocr.file_format is OcrFileFormat.CAMT054 else "OCR Giro"
                )
                cnt = len(parsed_ocr.payments)
                noun = "innbetaling" if cnt == 1 else "innbetalinger"
                return [
                    f"OCR-fil ({fmt_label}): {cnt} {noun}, "
                    f"totalt {_kroner(parsed_ocr.total_amount)} kr"
                ]
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
        return ["OCR- eller camt.054-fil"]

    if normalized.endswith(("/periodelas/laas", "/periodelas/laas-til", "/periodelas/laas-opp")):
        year = coerce_body_int(parsed.get("aar"))
        if year is None:
            return []
        if normalized.endswith("/periodelas/laas-til"):
            up_to = coerce_body_int(parsed.get("til_og_med_maaned"))
            if up_to is not None:
                return [f"Periodelås: låse åpne måneder til og med {year:04d}-{up_to:02d}"]
            return []
        month = coerce_body_int(parsed.get("maaned"))
        if month is None:
            return []
        verb = "låse opp" if normalized.endswith("/periodelas/laas-opp") else "låse"
        return [f"Periodelås: {verb} {year:04d}-{month:02d}"]

    return await describe_booking_and_ledger_targets(db, company, normalized, parsed, form=form)
