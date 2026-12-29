"""What a waiting request acts on, said by Myntos from the books.

A request a key asked for is shown to its person before they approve it, with
the route's own label («reversere en betaling») and whatever the key sent in
the body. For a route that acts on a record named in its path, that was not
enough: ``POST …/cashflow/{voucher_id}/reversal`` has no body, so the card said
which kind of thing would happen and never to what, and the only sentence
naming the voucher was the agent's own note. An agent that read a hostile
invoice (docs/agents-and-api.md rule 7) could ask to reverse one voucher and
say it was another, and the person had nothing of Myntos's to check it against.

So each record in the path is looked up here, through its company like every
sub-resource, and described in one line from what the books say about it. The
agent writes none of it. A record that is not there any more says so, because
the request will be refused for the same reason when it runs.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aksjonaer import service as aksjonaer_service
from myntos.amelding import service as amelding_service
from myntos.api.errors import is_handled_error
from myntos.auth._approval_fingerprints_body import coerce_body_int
from myntos.auth._approval_targets_extra import (
    EXTRA_DESCRIBE,
    EXTRA_GONE,
    EXTRA_NAMED,
    TargetRecordMissingError,
    describe_archive_document,
    describe_autopost_rule,
    describe_body_targets,
    describe_invoice_extra_attachment,
    describe_non_numeric_param,
    describe_payslip_line,
    describe_reminder_with_invoice,
    describe_skattemelding_attachment,
    describe_skattemelding_validation_job,
    gone_label_for,
    own_absence,
    own_shift,
)
from myntos.auth._approval_targets_ops import describe_skattemelding_filing_with_attachments
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.anlegg.register import get_asset
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.models import DocumentKind as AttesteringDocumentKind
from myntos.domain.bank.rules import get_rule as get_bank_rule
from myntos.domain.bank.service import get_line, get_statement
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringInterval,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service import get_document
from myntos.domain.fravaer import nav_sync as fravaer_nav_sync
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.laan import service as laan_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.dimensions import get_dimension, get_value
from myntos.domain.ledger.kontoplan import get_account
from myntos.domain.ledger.models import Company, Journal, PartyType, Transaction
from myntos.domain.ledger.parties import get_party
from myntos.domain.ledger.service import get_voucher
from myntos.domain.leverandor import credit_note_offset as leverandor_credit_note_offset
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn import nav_refund as nav_refund_service
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employee
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import IncomingDocumentType
from myntos.domain.periodisering import service as periodisering_service
from myntos.domain.produkter import service as produkt_service
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.errors import TravelClaimNotFoundError
from myntos.domain.reise.models import ClaimType, TravelClaim
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import QuoteKind
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.errors import TimeEntryNotFoundError
from myntos.domain.timer.models import TimeEntry
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.domain.verdipapirer.errors import SecurityTransactionNotFoundError
from myntos.domain.verdipapirer.models import SecurityEventType, SecurityTransaction
from myntos.integrations import ztl_service
from myntos.saft.jobs import ImportNotFoundError
from myntos.saft.models import ImportPurpose, SaftImport
from myntos.skattemelding import service as skattemelding_service

Describe = Callable[[AsyncSession, Company, str, int], Awaitable[str]]


def _dato(value: date) -> str:
    return value.strftime("%d.%m.%Y")


async def _voucher(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    voucher = await get_voucher(db, company=company, voucher_pk=pk)
    amount = sum((line.debit for line in voucher.lines), Decimal("0.00"))
    return (
        f"Bilag {voucher.transaction_id}, {_dato(voucher.transaction_date)}: "
        f"{voucher.description}, {_kroner(amount)} kr"
    )


async def _attachment(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/dokument/" in path:
        attachment = await bilag_service.get_attachment(db, company=company, attachment_id=pk)
        tx = await db.scalar(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id == attachment.transaction_pk, Journal.company_id == company.id)
        )
        voucher = f" på bilag {tx.transaction_id}" if tx is not None else ""
        return f"Vedlegget «{attachment.filename}»{voucher}"
    if "/utsendelse/faktura/" in path:
        return await describe_invoice_extra_attachment(db, company, pk)
    if "/skattemelding/" in path:
        return await describe_skattemelding_attachment(db, company, pk)
    return f"Vedlegget med nummer {pk}"


async def _document(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    # ``document_id`` is shared by ``/dokumentarkiv/{document_id}`` (company
    # document archive) and ``/faktura/{document_id}`` (sales invoices). Check
    # the path prefix first so deleting an archive document never displays a
    # draft invoice that happens to share the same numeric ID.
    if "/dokumentarkiv/" in path:
        return await describe_archive_document(db, company, pk)
    document = await get_document(db, company=company, document_pk=pk)
    kind = "kreditnota" if document.document_type == DocumentType.KREDITNOTA else "faktura"
    computed = faktura_totals.totals(document)
    currency = (document.currency_code or "NOK").upper()
    amount_text = (
        f"{_kroner(computed.payable)} kr"
        if currency == "NOK"
        else f"{_kroner(computed.payable)} {currency}"
    )
    vat_suffix = " inkl. mva" if computed.tax_total > Decimal("0.00") else ""
    line_count = len(document.lines)
    line_word = "linje" if line_count == 1 else "linjer"
    summary = f"{amount_text}{vat_suffix} ({line_count} {line_word})"
    if document.status == InvoiceStatus.UTKAST or document.document_number is None:
        return f"Utkast til {kind} til {document.buyer_name}, {summary}"
    issued = f", utstedt {_dato(document.issue_date)}" if document.issue_date else ""
    return (
        f"{kind.capitalize()} nr. {document.document_number} til {document.buyer_name}"
        f"{issued}, {summary}"
    )


async def _reminder(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    return await describe_reminder_with_invoice(db, company, pk)


async def _filing(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    # One parameter name for two tables: the path says which.
    if "/skattemelding/" in path:
        melding = await skattemelding_service.get_filing(db, company, pk)
        return await describe_skattemelding_filing_with_attachments(db, company, melding.year)
    filing = await mva_service.get_filing(db, company, pk)
    period = (
        f"{filing.year}"
        if filing.period_type == PeriodType.AAR.value
        else f"termin {filing.period_index} i {filing.year}"
    )
    category = " (primærnæring)" if filing.category == Meldingskategori.PRIMAERNAERING else ""
    return f"MVA-meldingen for {period}{category}"


async def _asset(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    asset = await get_asset(db, company=company, asset_id=pk)
    return f"Driftsmidlet «{asset.description}», anskaffet {_dato(asset.acquired_on)}"


async def _account(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    account = await get_account(db, company=company, account_pk=pk)
    return f"Konto {account.account_number} {account.description}"


async def _party(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    party = await get_party(db, company=company, party_pk=pk)
    kind = "Kunden" if party.party_type == PartyType.KUNDE else "Leverandøren"
    return f"{kind} {party.name}"


async def _bank_line(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    line = await get_line(db, company=company, line_pk=pk)
    text = line.counterparty_name or line.remittance or "uten tekst"
    way = "inn" if line.direction == CashFlowDirection.INN else "ut"
    return f"Banklinjen {_dato(line.booking_date)}: {text}, {_kroner(line.amount)} kr {way}"


async def _bank_rule(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/autopost/" in path:
        return await describe_autopost_rule(db, company, pk)
    rule = await get_bank_rule(db, company=company, rule_pk=pk)
    return f"Bankregelen «{rule.name}» ({rule.direction}, kategori {rule.type_code})"


async def _dimension(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    dimension = await get_dimension(db, company=company, dimension_pk=pk)
    return f"Dimensjonen «{dimension.description}»"


async def _dimension_value(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    value = await get_value(db, company=company, value_pk=pk)
    return f"«{value.description}» under {value.dimension_type.description}"


async def _import(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    # Two kinds share the id: the SAF-T files, which keep the plain name, and
    # the old program's printout, whose card says what goes into the archive
    # for good. Counted from the stored review, never the uploaded file's name,
    # which the key chose.
    if "/saft/vedlegg/" not in path:
        return f"SAF-T-innlesingen med nummer {pk}"
    job = await db.scalar(
        select(SaftImport).where(
            SaftImport.id == pk,
            SaftImport.company_id == company.id,
            SaftImport.purpose == ImportPurpose.VEDLEGG.value,
        )
    )
    if job is None:
        raise ImportNotFoundError("finner ikke opplastingen")
    review = job.review or {}
    return (
        f"Utskriften av bilag fra Tripletex (opplasting {pk}): "
        f"{review.get('documents', 0)} dokumenter fra {review.get('to_attach', 0)} bilag "
        "legges i bilagsarkivet"
    )


async def _incoming_invoice(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    doc = await peppol_service.get_incoming(db, company=company, incoming_id=pk)
    kind = (
        "Innkommende kreditnota"
        if doc.document_type is IncomingDocumentType.KREDITNOTA
        else "Innkommende faktura"
    )
    dated = f", {_dato(doc.issue_date)}" if doc.issue_date else ""
    return (
        f"{kind} nr. {doc.invoice_number} fra {doc.seller_name}{dated}, "
        f"{_kroner(doc.gross_amount)} {doc.currency}"
    )


async def _incoming_mail(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    doc = await mottak_service.get_mail_document(db, company=company, mail_id=pk)
    if doc.source_kind == "opplasting":
        note = f" «{doc.subject}»" if doc.subject and doc.subject != doc.filename else ""
        return f"Opplastet bilag{note} ({doc.filename})"
    subject = f" «{doc.subject}»" if doc.subject else ""
    return f"E-postfaktura{subject} ({doc.filename}) fra {doc.sender_email}"


async def _share_class(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    sc = await aksjonaer_service.get_share_class(db, company, pk)
    return f"Aksjeklassen {sc.code} ({sc.name})"


async def _shareholder(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    holder = await aksjonaer_service.get_shareholder(db, company, pk)
    return f"Aksjonæren {holder.name}"


async def _share_event(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/anlegg/" in path:
        anlegg_ev = await anlegg_regnskapsmessig.get_event(db, company=company, event_id=pk)
        kind = (
            "Nedskrivningen"
            if anlegg_ev.event_type == anlegg_regnskapsmessig.EVENT_WRITEDOWN
            else "Regnskapsmessig avskrivning"
        )
        return (
            f"{kind} på «{anlegg_ev.asset.description}» "
            f"({_dato(anlegg_ev.event_date)}, {_kroner(anlegg_ev.amount)} kr)"
        )
    if "/koblinger/" in path:
        from myntos.domain.koblinger import service as koblinger_service

        cev, _conn = await koblinger_service.get_event(db, company=company, event_id=pk)
        return (
            f"Synkronisert oppgjør fra {cev.provider} ({cev.reference}, "
            f"{_dato(cev.event_date)}, {_kroner(cev.net_amount)} {cev.currency})"
        )
    if "/verdipapirer/" in path:
        return await _security_event(db, company, pk)
    ev = await aksjonaer_service.get_event(db, company, pk)
    return f"Aksjehendelsen ({ev.event_type}) {_dato(ev.event_date)}"


_SECURITY_EVENT_LABELS: dict[str, str] = {
    SecurityEventType.KJOP.value: "kjøp",
    SecurityEventType.SALG.value: "salg",
    SecurityEventType.UTBYTTE.value: "utbytte",
    SecurityEventType.VERDIENDRING.value: "verdiendring",
}


async def _security_event(db: AsyncSession, company: Company, pk: int) -> str:
    from sqlalchemy.orm import selectinload

    event = await db.scalar(
        select(SecurityTransaction)
        .options(selectinload(SecurityTransaction.security))
        .where(SecurityTransaction.id == pk, SecurityTransaction.company_id == company.id)
    )
    if event is None:
        raise SecurityTransactionNotFoundError("finner ikke verdipapirhendelsen")
    kind = _SECURITY_EVENT_LABELS.get(event.event_type, event.event_type)
    sec_name = (
        event.security.name if event.security is not None else f"verdipapir #{event.security_id}"
    )
    return (
        f"Verdipapirhendelsen ({kind}) for «{sec_name}» "
        f"({_dato(event.event_date)}, {_kroner(event.gross_amount)} kr)"
    )


async def _security(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    sec = await verdipapirer_service.get_security(db, company=company, security_id=pk)
    return (
        f"Verdipapiret «{sec.name}» (konto {sec.account_code}, "
        f"bokført {_kroner(sec.book_value)} kr)"
    )


async def _formue_valuation(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    val = await verdipapirer_service.get_formue_valuation(db, company=company, valuation_id=pk)
    return f"Formuesverdien «{val.label}» for {val.tax_year} ({_kroner(val.formue_value)} kr)"


async def _commerce_connection(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    from myntos.domain.koblinger import service as koblinger_service

    conn = await koblinger_service.get_connection(db, company, pk)
    return f"Tilkoblingen «{conn.display_name}» ({conn.provider})"


async def _aksjonaer_filing(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    filing = await aksjonaer_service.get_filing(db, company, pk)
    return f"Aksjonærregisteroppgaven for {filing.year} (aksjeklasse {filing.share_class_code})"


async def _aarsregnskap_filing(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    filing = await aarsregnskap_service.get_filing(db, company, pk)
    return f"Årsregnskapet for {filing.year}"


async def _supplier_invoice(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=pk
    )
    kind = "Leverandørkreditnota" if invoice.is_credit_note else "Leverandørfaktura"
    return (
        f"{kind} nr. {invoice.invoice_number} fra {invoice.party.name}, "
        f"{_kroner(invoice.gross_amount)} {invoice.currency}"
    )


async def _supplier_prepayment(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    row = await leverandor_prepayments.get_prepayment_row(db, company=company, prepayment_id=pk)
    return (
        f"Forskuddsbetaling til {row.party.name} {_dato(row.payment_date)} "
        f"(konto {row.prepayment_account_code}, {_kroner(row.amount)} kr)"
    )


async def _prepayment_application(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    if "/leverandorfakturaer/avregninger/" in path:
        cn_app = await leverandor_credit_note_offset.get_application_row(
            db, company=company, application_id=pk
        )
        currency = "kr" if cn_app.credit_note.currency == "NOK" else cn_app.credit_note.currency
        return (
            f"Kreditnotaavregning {_dato(cn_app.applied_date)} av kreditnota nr. "
            f"{cn_app.credit_note.invoice_number} mot faktura nr. "
            f"{cn_app.supplier_invoice.invoice_number} "
            f"({_kroner(cn_app.applied_amount)} {currency})"
        )
    app = await leverandor_prepayments.get_application_row(db, company=company, application_id=pk)
    return (
        f"Forskuddsavregning {_dato(app.applied_date)} mot faktura nr. "
        f"{app.supplier_invoice.invoice_number} ({_kroner(app.applied_amount)} kr)"
    )


async def _accrual_schedule(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    schedule = await periodisering_service.get_schedule_row(db, company=company, schedule_id=pk)
    return (
        f"Periodiseringsplanen «{schedule.description}» "
        f"({_kroner(schedule.total_amount)} kr over {schedule.months} måneder fra "
        f"{schedule.start_year}-{schedule.start_month:02d})"
    )


async def _product(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    product = await produkt_service.get_product(db, company=company, product_id=pk)
    return f"Produktet {product.product_number} «{product.name}» ({_kroner(product.unit_price)} kr)"


async def _quote(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    quote = await tilbud_service.get_quote(db, company=company, quote_id=pk)
    label = "Ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Tilbud"
    computed = tilbud_service.quote_totals(quote)
    vat_suffix = " inkl. mva" if computed.tax_total > Decimal("0.00") else ""
    line_count = len(quote.lines)
    line_word = "linje" if line_count == 1 else "linjer"
    return (
        f"{label} {quote.quote_number} til {quote.buyer_name}, "
        f"{_kroner(computed.payable)} kr{vat_suffix} ({line_count} {line_word})"
    )


_RECURRING_INTERVAL_LABELS: dict[RecurringInterval, str] = {
    RecurringInterval.MAANEDLIG: "månedlig",
    RecurringInterval.KVARTALSVIS: "kvartalsvis",
    RecurringInterval.HALVAARLIG: "halvårlig",
    RecurringInterval.AARLIG: "årlig",
}


async def _recurring_invoice(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    template = await recurring_service.get_recurring(db, company=company, recurring_id=pk)
    interval_label = _RECURRING_INTERVAL_LABELS.get(template.interval, str(template.interval))
    currency = (template.currency_code or "NOK").upper()
    summary_parts = [interval_label]
    try:
        parsed_lines = recurring_service.parse_lines(template.lines_json)
        unsaved_lines = [
            SalesDocumentLine(
                tax_code=item.tax_code,
                tax_rate=TAX_CODES_BY_CODE[item.tax_code].rate
                if item.tax_code in TAX_CODES_BY_CODE
                else Decimal("0"),
                net_amount=faktura_totals.line_net(
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    discount_rate=item.discount_rate,
                ),
            )
            for item in parsed_lines
        ]
        unsaved_doc = SalesDocument(
            reverse_charge=bool(template.reverse_charge),
            document_discount_rate=template.document_discount_rate,
            document_discount_amount=template.document_discount_amount,
            lines=unsaved_lines,
        )
        computed = faktura_totals.totals(unsaved_doc)
        line_word = "linje" if len(parsed_lines) == 1 else "linjer"
        summary_parts.append(f"{len(parsed_lines)} {line_word}")
        summary_parts.append(f"{_kroner(computed.payable)} {currency}")
    except InvalidRecurringInvoiceError:
        pass
    summary_parts.append(f"neste {_dato(template.next_issue_date)}")
    return (
        f"Den faste fakturaen «{template.title}» til {template.party.name} "
        f"({', '.join(summary_parts)})"
    )


def _format_claim(claim: TravelClaim) -> str:
    labels = {
        ClaimType.REISEREGNING.value: "Reiseregningen",
        ClaimType.UTLEGG.value: "Utleggsrapporten",
        ClaimType.KJOREBOK.value: "Kjøreboken",
    }
    label = labels.get(claim.claim_type, "Reisekravet")
    return (
        f"{label} nr. {claim.claim_number} «{claim.title}» "
        f"({claim.claimant_name}, {_kroner(claim.total_amount)} kr)"
    )


async def _claim(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    # One parameter name for two tables: /lonn/nav-refusjon/ vs /reise/.
    if "/lonn/nav-refusjon/" in path:
        nav = await nav_refund_service.get_nav_refund(db, company, pk)
        total = nav.refund_amount + nav.feriepenger_refund_amount
        emp_name = nav.employee.full_name if nav.employee else f"ansatt #{nav.employee_id}"
        return (
            f"NAV-refusjonskravet ({nav.kind}) for {emp_name}, "
            f"{_dato(nav.period_from)} til {_dato(nav.period_to)} ({_kroner(total)} kr)"
        )
    claim = await reise_service.get_claim_row(db, company=company, claim_id=pk)
    return _format_claim(claim)


async def _own_claim(
    db: AsyncSession, company: Company, path: str, pk: int, *, user_id: int | None
) -> str:
    """Describe a claim only when it belongs to ``user_id`` (matches ansattportal ownership)."""
    if user_id is None or "/ansatt/utlegg/" not in path:
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    own_emp_id = await db.scalar(
        select(Employee.id).where(
            Employee.company_id == company.id,
            Employee.user_id == user_id,
        )
    )
    claim = await reise_service.get_claim_row(db, company=company, claim_id=pk)
    is_own = (own_emp_id is not None and claim.employee_id == own_emp_id) or (
        claim.employee_id is None and claim.created_by_user_id == user_id
    )
    if not is_own:
        raise TravelClaimNotFoundError("finner ikke utlegget eller reiseregningen")
    return _format_claim(claim)


async def _project(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    project = await timer_service.get_project(db, company=company, project_id=pk)
    return f"Prosjektet {project.code} «{project.name}»"


def _format_time_entry(entry: TimeEntry) -> str:
    return (
        f"Timeregistreringen {_dato(entry.worked_on)} på {entry.project.code} "
        f"({entry.hours} timer, {entry.activity})"
    )


async def _time_entry(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    entry = await timer_service.get_time_entry(db, company=company, entry_id=pk)
    return _format_time_entry(entry)


async def _own_time_entry(
    db: AsyncSession, company: Company, path: str, pk: int, *, user_id: int | None
) -> str:
    """Describe a time entry only when ``entry.user_id == user_id``."""
    if user_id is None or "/timelister/meg/registreringer/" not in path:
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    entry = await timer_service.get_time_entry(db, company=company, entry_id=pk)
    if entry.user_id != user_id:
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    return _format_time_entry(entry)


async def _rebill_expense(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    expense = await timer_service.get_rebill_expense(db, company=company, expense_id=pk)
    return (
        f"Utlegget «{expense.description}» på {expense.project.code} "
        f"({_kroner(expense.cost_amount)} kr)"
    )


async def _employee(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    emp = await lonn_service.get_employee(db, company, pk)
    return f"Den ansatte {emp.full_name}"


async def _employment(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    employment = await lonn_service.get_employment(db, company, pk)
    return f"Arbeidsforholdet {employment.arbeidsforhold_id} (fra {_dato(employment.start_date)})"


async def _payroll_run(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    run = await lonn_service.get_payroll_run(db, company, pk)
    return (
        f"Lønnskjøringen for {run.period} (utbetaling {_dato(run.payday)}, "
        f"brutto {_kroner(run.total_gross)} kr, netto {_kroner(run.total_net)} kr)"
    )


async def _amelding(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    sub = await amelding_service.get_submission(db, company, pk)
    return f"A-meldingen for {sub.period} (status {sub.status})"


async def _attestering_rule(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    rule = await attestering_service.get_rule_row(db, company=company, rule_id=pk)
    return f"Attesteringsregelen «{rule.name}» (prioritet {rule.priority})"


async def _attestering_request(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    req = await attestering_service.get_request_row(db, company=company, request_id=pk)
    kind = (
        "leverandørfaktura"
        if req.document_kind == AttesteringDocumentKind.LEVERANDORFAKTURA.value
        else "reiseregning/utlegg"
    )
    return (
        f"Attesteringsforespørselen for {kind} #{req.document_id} "
        f"({_kroner(req.amount)} kr, status {req.status})"
    )


async def _loan(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    loan = await laan_service.get_loan_row(db, company=company, loan_id=pk)
    return (
        f"Lånet «{loan.name}» hos {loan.lender_name} "
        f"(konto {loan.liability_account_number}, hovedstol {_kroner(loan.principal_amount)} kr)"
    )


async def _loan_event(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    event = await laan_service.get_loan_event_row(db, company=company, loan_event_id=pk)
    labels = {
        "utbetaling": "Låneutbetalingen",
        "utvidelse": "Låneutvidelsen",
        "termin": "Låneterminen",
        "ekstra_avdrag": "Det ekstra avdraget",
        "renter": "Renteposteringen",
    }
    label = labels.get(event.event_type, "Lånehendelsen")
    return f"{label} {_dato(event.event_date)} ({_kroner(event.total_amount)} kr)"


async def _dividend(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    decision = await laan_service.get_dividend_row(db, company=company, dividend_id=pk)
    return (
        f"Utbyttevedtaket for {decision.fiscal_year} ({decision.kind}, "
        f"{_kroner(decision.total_amount)} kr)"
    )


async def _dividend_payout(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    payout = await laan_service.get_dividend_payout_row(db, company=company, dividend_payout_id=pk)
    return f"Utbytteutbetalingen {_dato(payout.paid_on)} ({_kroner(payout.amount)} kr)"


async def _bank_payment_instruction(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    instr = await ztl_service.get_payment_instruction(db, company=company, instruction_id=pk)
    amt = (
        f"{_kroner(instr.amount)} kr"
        if instr.currency == "NOK"
        else f"{instr.currency} {instr.amount}"
    )
    return (
        f"PSD2-betalingen til {instr.creditor_name} ({amt}, "
        f"forfall {_dato(instr.due_date)}, status {instr.status})"
    )


async def _connected_account(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    acct = await ztl_service.get_connected_account(db, company=company, connected_account_id=pk)
    label = acct.name or acct.bban or acct.iban or f"#{acct.id}"
    number = acct.bban or acct.iban
    suffix = f" ({number})" if number and number != label else ""
    return f"PSD2-bankkontoen {label}{suffix}"


async def _bank_consent(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    consent = await ztl_service.get_company_consent(db, company=company, consent_id=pk)
    bank = consent.bank_name or consent.bic or consent.provider
    sync_note = "autosynk på" if consent.auto_sync_enabled else "autosynk av"
    return f"PSD2-banksamtykket hos {bank} (status {consent.status}, {sync_note})"


async def _bank_statement(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    stmt = await get_statement(db, company=company, statement_pk=pk)
    return (
        f"Kontoutskriften for {stmt.bank_account.account} "
        f"({_dato(stmt.from_date)} til {_dato(stmt.to_date)})"
    )


async def _inntektsmelding_draft(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, pk)
    emp_name = draft.employee.full_name if draft.employee else f"ansatt #{draft.employee_id}"
    monthly_income = (
        draft.overridden_monthly_income
        if draft.overridden_monthly_income is not None
        else draft.calculated_monthly_income
    )
    refund_suffix = ""
    if draft.employer_requests_refund:
        refund_amt = (
            draft.refund_amount_monthly
            if draft.refund_amount_monthly is not None
            else monthly_income
        )
        refund_suffix = f", refusjon {_kroner(refund_amt)} kr/mnd"
    return (
        f"Inntektsmeldingen ({draft.ytelse}) for {emp_name}, "
        f"første fraværsdag {_dato(draft.first_absence_day)}, "
        f"beregnet månedslønn {_kroner(monthly_income)} kr{refund_suffix}"
    )


async def _nav_sykmelding(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    row = await fravaer_nav_sync.get_nav_sykmelding(db, company, pk)
    emp_label = row.employee.full_name if row.employee else (row.employee_name or row.fnr_masked)
    return (
        f"NAV-sykmeldingen for {emp_label} "
        f"({_dato(row.start_date)} til {_dato(row.end_date)}, {row.degree_percent:.0f} %)"
    )


async def _nav_forespoersel(db: AsyncSession, company: Company, path: str, pk: int) -> str:
    row = await fravaer_nav_sync.get_nav_forespoersel(db, company, pk)
    emp_label = row.employee.full_name if row.employee else row.fnr_masked
    return f"NAV-forespørselen om inntektsmelding ({row.ytelse}) for {emp_label}"


_DESCRIBE: dict[str, Describe] = {
    "voucher_id": _voucher,
    "attachment_id": _attachment,
    "document_id": _document,
    "reminder_id": _reminder,
    "product_id": _product,
    "quote_id": _quote,
    "recurring_id": _recurring_invoice,
    "supplier_invoice_id": _supplier_invoice,
    "credit_note_id": _supplier_invoice,
    "prepayment_id": _supplier_prepayment,
    "application_id": _prepayment_application,
    "filing_id": _filing,
    "asset_id": _asset,
    "account_id": _account,
    "party_pk": _party,
    "line_id": _bank_line,
    "rule_id": _bank_rule,
    "dimension_id": _dimension,
    "dimension_value_id": _dimension_value,
    "import_id": _import,
    "incoming_id": _incoming_invoice,
    "mail_id": _incoming_mail,
    "share_class_id": _share_class,
    "shareholder_id": _shareholder,
    "event_id": _share_event,
    "security_id": _security,
    "valuation_id": _formue_valuation,
    "connection_id": _commerce_connection,
    "aksjonaer_filing_id": _aksjonaer_filing,
    "aarsregnskap_filing_id": _aarsregnskap_filing,
    "schedule_id": _accrual_schedule,
    "claim_id": _claim,
    "project_id": _project,
    "entry_id": _time_entry,
    "expense_id": _rebill_expense,
    "employee_id": _employee,
    "employment_id": _employment,
    "payroll_run_id": _payroll_run,
    "amelding_id": _amelding,
    "attestering_rule_id": _attestering_rule,
    "attestering_request_id": _attestering_request,
    "loan_id": _loan,
    "loan_event_id": _loan_event,
    "dividend_id": _dividend,
    "dividend_payout_id": _dividend_payout,
    "instruction_id": _bank_payment_instruction,
    "connected_account_id": _connected_account,
    "consent_id": _bank_consent,
    "statement_id": _bank_statement,
    "draft_id": _inntektsmelding_draft,
    "sykmelding_id": _nav_sykmelding,
    "forespoersel_id": _nav_forespoersel,
    "party_id": _party,
    "transaction_pk": _voucher,
    "adjustment_id": _voucher,
    "reclassification_id": _voucher,
    "retroactive_id": _voucher,
    "transfer_id": _voucher,
    **EXTRA_DESCRIBE,
}

# Records with no lookup of their own above, named so the person at least
# sees which one. Plain, because a guess at a description would be worse than
# none.
_NAMED: dict[str, str] = {
    "adjustment_id": "Mva-justeringen",
    "reading_id": "Lesingen av bilaget",
    "payroll_line_id": "Lønnsslippen",
    **EXTRA_NAMED,
}

_GONE: dict[str, str] = {
    **EXTRA_GONE,
    "voucher_id": "Bilaget",
    "attachment_id": "Vedlegget",
    "document_id": "Fakturaen",
    "reminder_id": "Purringen",
    "product_id": "Produktet",
    "quote_id": "Tilbudet",
    "recurring_id": "Den faste fakturaen",
    "supplier_invoice_id": "Leverandørfakturaen",
    "credit_note_id": "Leverandørkreditnotaen",
    "prepayment_id": "Forskuddsbetalingen",
    "application_id": "Forskuddsavregningen",
    "filing_id": "Meldingen",
    "asset_id": "Driftsmidlet",
    "account_id": "Kontoen",
    "party_pk": "Kunden eller leverandøren",
    "line_id": "Banklinjen",
    "rule_id": "Bankregelen",
    "dimension_id": "Dimensjonen",
    "dimension_value_id": "Verdien",
    "import_id": "Opplastingen",
    "incoming_id": "Den innkommende e-fakturaen",
    "mail_id": "E-postfakturaen",
    "share_class_id": "Aksjeklassen",
    "shareholder_id": "Aksjonæren",
    "event_id": "Aksjehendelsen",
    "security_id": "Verdipapiret",
    "valuation_id": "Formuesverdien",
    "aksjonaer_filing_id": "Aksjonærregisteroppgaven",
    "aarsregnskap_filing_id": "Årsregnskapet",
    "schedule_id": "Periodiseringsplanen",
    "claim_id": "Reiseregningen",
    "project_id": "Prosjektet",
    "entry_id": "Timeregistreringen",
    "expense_id": "Utlegget",
    "employee_id": "Den ansatte",
    "employment_id": "Arbeidsforholdet",
    "payroll_run_id": "Lønnskjøringen",
    "amelding_id": "A-meldingen",
    "attestering_rule_id": "Attesteringsregelen",
    "attestering_request_id": "Attesteringsforespørselen",
    "loan_id": "Lånet",
    "loan_event_id": "Lånehendelsen",
    "dividend_id": "Utbyttevedtaket",
    "dividend_payout_id": "Utbytteutbetalingen",
    "instruction_id": "PSD2-betalingen",
    "connected_account_id": "PSD2-bankkontoen",
    "consent_id": "PSD2-banksamtykket",
    "statement_id": "Kontoutskriften",
    "draft_id": "Inntektsmeldingen",
    "sykmelding_id": "NAV-sykmeldingen",
    "forespoersel_id": "NAV-forespørselen",
}


def path_parameters(app: Any, method: str, path: str) -> dict[str, str]:
    """The named parts of ``path``, read off the route it goes to.

    Matched against the published document in the order
    :func:`myntos.auth.approvals.operation_for` uses, so the template found
    here is the one the request was held for.
    """
    openapi = getattr(app, "openapi", None)
    if openapi is None:
        return {}
    paths: dict[str, dict[str, Any]] = openapi()["paths"]
    for template in sorted(paths, key=lambda each: each.count("{")):
        if method.lower() not in paths[template]:
            continue
        names = re.findall(r"\{([^/{}]+)\}", template)
        literal = re.split(r"\{[^/{}]+\}", template)
        match = re.fullmatch("([^/]+)".join(re.escape(part) for part in literal), path)
        if match is not None:
            return dict(zip(names, match.groups(), strict=True))
    return {}


def _is_allowed_employee_target_path(company: Company, path: str) -> bool:
    if "//" in path:
        return False
    normalized = path.rstrip("/")
    segments = normalized.split("/")
    if "." in segments or ".." in segments:
        return False
    company_prefix = f"/api/v1/companies/{company.id}"
    if not normalized.startswith(company_prefix + "/"):
        return False
    subpath = normalized.removeprefix(company_prefix)
    return subpath.startswith(("/ansatt/", "/timelister/meg/"))


async def describe(
    db: AsyncSession,
    app: Any,
    company: Company,
    method: str,
    path: str,
    *,
    role: OrganizationRole | None = None,
    user_id: int | None = None,
    body: bytes | None = None,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
) -> list[str]:
    """One line for each record the request's path or JSON body names, the company aside.

    When ``role`` lacks ``ledger:read`` (``ansatt``), only allowed employee
    self-service paths (``/ansatt/`` and ``/timelister/meg/``) are described,
    and lookups verify caller ownership so neither books nor colleagues' data
    can leak through ``/godkjenning/``.
    """
    can_read_books = role is None or has_permission(role, Permission.LEDGER_READ)
    if not can_read_books and not _is_allowed_employee_target_path(company, path):
        return []
    lines: list[str] = []
    resolvers = {**_DESCRIBE, **ext.approval_target_resolvers()}
    fallbacks = {**_GONE, **ext.approval_fallback_labels()}
    raw_params = path_parameters(app, method, path)
    for name, raw in raw_params.items():
        if name == "company_id":
            continue
        if name == "job_id" and "/skattemelding/" in path:
            if can_read_books and raw.strip():
                path_year = coerce_body_int(raw_params.get("year") or raw_params.get("aar"))
                lines.append(
                    await describe_skattemelding_validation_job(
                        db, company, raw.strip(), year=path_year
                    )
                )
            continue
        if name == "transaction_id" and "/betalinger/bankkobling/" in path:
            if can_read_books:
                non_numeric = describe_non_numeric_param(name, raw, path)
                if non_numeric is not None:
                    lines.append(non_numeric)
            continue
        cleaned = raw.strip().removeprefix("+")
        if not (cleaned.isascii() and cleaned.isdigit()):
            if can_read_books:
                non_numeric = describe_non_numeric_param(name, raw, path)
                if non_numeric is not None:
                    lines.append(non_numeric)
            continue
        pk = int(cleaned)
        if not can_read_books:
            try:
                if name == "claim_id":
                    lines.append(await _own_claim(db, company, path, pk, user_id=user_id))
                elif name == "entry_id":
                    lines.append(await _own_time_entry(db, company, path, pk, user_id=user_id))
                elif name == "absence_id":
                    lines.append(await own_absence(db, company, path, pk, user_id=user_id))
                elif name == "shift_id":
                    lines.append(await own_shift(db, company, path, pk, user_id=user_id))
                else:
                    continue
            except Exception as exc:
                if not (isinstance(exc, TargetRecordMissingError) or is_handled_error(exc)):
                    raise
                gone = gone_label_for(name, path, fallbacks, _NAMED)
                lines.append(f"{gone} finnes ikke i regnskapet")
            continue
        describe_one = resolvers.get(name)
        if describe_one is None:
            lines.append(f"{_NAMED.get(name, name)} med nummer {pk}")
            continue
        try:
            lines.append(await describe_one(db, company, path, pk))
        except Exception as exc:
            if not (isinstance(exc, TargetRecordMissingError) or is_handled_error(exc)):
                raise
            gone = gone_label_for(name, path, fallbacks, _NAMED)
            lines.append(f"{gone} finnes ikke i regnskapet")

    if can_read_books:
        lines.extend(
            await describe_body_targets(
                db,
                company,
                path,
                body,
                query=query,
                form=form,
                files=files,
                describe_sales_document=_document,
                describe_supplier_invoice=_supplier_invoice,
                describe_quote=_quote,
                describe_reminder_with_invoice=describe_reminder_with_invoice,
                describe_payslip_line=describe_payslip_line,
                describe_bank_line=_bank_line,
                describe_timesheet_period=EXTRA_DESCRIBE["period_id"],
                describe_voucher=_voucher,
                describe_incoming_mail=_incoming_mail,
                missing_error_cls=TargetRecordMissingError,
                is_handled_error=is_handled_error,
            )
        )
    return lines
