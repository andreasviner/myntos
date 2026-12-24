"""Transactional batch posting and audit trail for automatic incoming invoice posting."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import bankkonto, cashflow, landbruk, parties
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidOrgnrError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Party,
    PartyType,
    Transaction,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak.autopost_models import (
    AutopostAuditEntry,
    AutopostDecision,
    AutopostSettings,
    AutopostSourceKind,
)
from myntos.domain.mottak.errors import MailDocumentAlreadyBookedError
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

from .evaluation import preview_incoming_batch
from .gates import _load_valid_purchase_accounts_and_tax
from .rules import get_settings
from .types import (
    AutopostDisabledError,
    AutopostRunResult,
    IncomingEvaluation,
    KiAskFn,
    _clean_orgnr_for_match,
    logger,
)


def _purchase_type_code_for_account(company: Company, account: Account) -> str:
    """Resolve a compatible purchase ``CashFlowType.code`` for ``account``."""
    for entry in cashflow.types_for(
        CashFlowDirection.UT,
        segments=landbruk.segments_for(company),
        organisation_form=company.organisation_form,
    ):
        if (
            entry.books_as is CashFlowDirection.UT
            and entry.account_number == account.account_number
        ):
            return entry.code
    if account.account_type is AccountType.EIENDEL:
        return "driftsmiddel"
    if account.account_type is AccountType.GJELD:
        return "avdrag_lan"
    return "annen_kostnad"


async def _resolve_or_create_supplier_party(
    db: AsyncSession,
    *,
    company: Company,
    supplier_name: str,
    supplier_orgnr: str | None,
    ehf_doc: PeppolIncomingDocument | None = None,
) -> int:
    norm_orgnr = _clean_orgnr_for_match(supplier_orgnr)
    if norm_orgnr:
        existing_id = await db.scalar(
            select(Party.id).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
                Party.orgnr == norm_orgnr,
            )
        )
        if existing_id is not None:
            return int(existing_id)

    cleaned_name = supplier_name.strip() or "Ukjent leverandør"
    existing_by_name = await db.scalar(
        select(Party.id).where(
            Party.company_id == company.id,
            Party.party_type == PartyType.LEVERANDOR,
            func.lower(Party.name) == cleaned_name.lower(),
        )
    )
    if existing_by_name is not None:
        return int(existing_by_name)

    valid_orgnr: str | None = None
    if norm_orgnr:
        try:
            valid_orgnr = validate_orgnr(norm_orgnr)
        except InvalidOrgnrError:
            valid_orgnr = None

    addr_line: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country = "NO"
    if ehf_doc is not None:
        try:
            parsed = ubl_reader.parse_ehf(
                ehf_doc.ehf_xml.encode("utf-8"), fallback_sender=ehf_doc.seller_peppol_id
            )
            addr_line = parsed.seller_address_line
            postal_code = parsed.seller_postal_code
            city = parsed.seller_city
            country = parsed.seller_country
        except ubl_reader.InvalidEhfXmlError:
            logger.exception("Could not parse stored EHF XML for incoming document %s", ehf_doc.id)

    party = await parties.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name=cleaned_name[:255],
        orgnr=valid_orgnr,
        address_line=addr_line,
        postal_code=postal_code,
        city=city,
        country=country,
    )
    return party.id


def _build_supplier_lines(
    company: Company,
    evaluation: IncomingEvaluation,
    valid_accounts: dict[str, Account],
) -> list[SupplierInvoiceLineInput]:
    """Turn evaluated lines into ``SupplierInvoiceLineInput`` items matching total exactly."""
    distinct_codings = {
        (ln.account_number, ln.tax_code, ln.dimension_value_id) for ln in evaluation.lines
    }
    if len(distinct_codings) == 1:
        first = evaluation.lines[0]
        assert first.account_number is not None  # noqa: S101 - verified eligible
        account = valid_accounts[first.account_number]
        type_code = _purchase_type_code_for_account(company, account)
        dims = (first.dimension_value_id,) if first.dimension_value_id is not None else ()
        return [
            SupplierInvoiceLineInput(
                type_code=type_code,
                gross_amount=evaluation.amount_nok,
                tax_code=first.tax_code,
                account_number=account.account_number,
                description=first.description[:255],
                dimension_value_ids=dims,
            )
        ]

    inputs: list[SupplierInvoiceLineInput] = []
    for ln in evaluation.lines:
        assert ln.account_number is not None  # noqa: S101 - verified eligible
        account = valid_accounts[ln.account_number]
        type_code = _purchase_type_code_for_account(company, account)
        dims = (ln.dimension_value_id,) if ln.dimension_value_id is not None else ()
        inputs.append(
            SupplierInvoiceLineInput(
                type_code=type_code,
                gross_amount=ln.gross_amount,
                tax_code=ln.tax_code,
                account_number=account.account_number,
                description=ln.description[:255],
                dimension_value_ids=dims,
            )
        )
    return inputs


async def _post_evaluated_ehf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    settings: AutopostSettings,
    evaluation: IncomingEvaluation,
    valid_accounts: dict[str, Account],
    user_id: int | None,
    agent_key_id: int | None,
) -> tuple[Transaction, int | None]:
    ehf_doc = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == evaluation.source_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if ehf_doc is None or ehf_doc.status is not IncomingStatus.NY:
        raise MailDocumentAlreadyBookedError("e-fakturaen er allerede behandlet")

    assert evaluation.invoice_date is not None  # noqa: S101 - checked by safety gate
    booking_date = evaluation.invoice_date
    kind = "kreditnota" if evaluation.is_credit_note else "faktura"
    voucher_desc = f"{ehf_doc.seller_name}, {kind} {ehf_doc.invoice_number}"[:255]
    supplier_party_id = await _resolve_or_create_supplier_party(
        db,
        company=company,
        supplier_name=ehf_doc.seller_name,
        supplier_orgnr=ehf_doc.seller_orgnr,
        ehf_doc=ehf_doc,
    )
    line_inputs = _build_supplier_lines(company, evaluation, valid_accounts)

    supplier_invoice_id: int | None = None
    if settings.book_as_supplier_invoice:
        resolved_due = (
            evaluation.due_date
            if evaluation.due_date is not None and evaluation.due_date >= booking_date
            else booking_date
        )
        resolved_bank: str | None = None
        if ehf_doc.seller_bank_account:
            try:
                resolved_bank = bankkonto.validate_bank_account(ehf_doc.seller_bank_account)
            except InvalidBankAccountError:
                resolved_bank = None
        supplier_invoice = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier_party_id,
            invoice_number=ehf_doc.invoice_number,
            invoice_date=booking_date,
            due_date=resolved_due,
            lines=line_inputs,
            description=voucher_desc,
            payment_reference=ehf_doc.payment_reference,
            supplier_bank_account=resolved_bank,
            currency="NOK",
            is_credit_note=evaluation.is_credit_note,
            created_by_user_id=user_id,
        )
        voucher = supplier_invoice.transaction
        supplier_invoice_id = supplier_invoice.id
    else:
        only = line_inputs[0]
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=only.type_code,
            occurred_on=booking_date,
            gross_amount=only.gross_amount,
            description=voucher_desc,
            tax_code=only.tax_code,
            payment_method=PaymentMethod.BANK,
            party_pk=supplier_party_id,
            created_by_user_id=user_id,
            account_number=only.account_number,
            dimension_value_ids=only.dimension_value_ids,
        )

    if agent_key_id is not None:
        voucher.created_via_agent_key_id = agent_key_id

    await peppol_service.attach_incoming_ehf_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        document=ehf_doc,
        uploaded_by_user_id=user_id,
    )

    ehf_doc.status = IncomingStatus.BOKFORT
    ehf_doc.voucher_id = voucher.id
    ehf_doc.booked_at = utc_now()
    await db.flush()
    return voucher, supplier_invoice_id


async def _post_evaluated_mail(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    settings: AutopostSettings,
    evaluation: IncomingEvaluation,
    valid_accounts: dict[str, Account],
    user_id: int | None,
    agent_key_id: int | None,
) -> tuple[Transaction, int | None]:
    mail_doc = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.id == evaluation.source_id,
            IncomingMailDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if mail_doc is None or mail_doc.status is not MailDocumentStatus.NY:
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede behandlet")

    assert evaluation.invoice_date is not None  # noqa: S101 - checked by safety gate
    booking_date = evaluation.invoice_date
    line_inputs = _build_supplier_lines(company, evaluation, valid_accounts)
    text = (mail_doc.subject or evaluation.lines[0].description or mail_doc.filename).strip()[:255]
    supplier_party_id = await _resolve_or_create_supplier_party(
        db,
        company=company,
        supplier_name=evaluation.supplier_name,
        supplier_orgnr=evaluation.supplier_orgnr,
    )

    supplier_invoice_id: int | None = None
    if settings.book_as_supplier_invoice:
        assert evaluation.invoice_number is not None  # noqa: S101 - checked by safety gate
        resolved_due = (
            evaluation.due_date
            if evaluation.due_date is not None and evaluation.due_date >= booking_date
            else booking_date
        )
        supplier_invoice = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier_party_id,
            invoice_number=evaluation.invoice_number,
            invoice_date=booking_date,
            due_date=resolved_due,
            lines=line_inputs,
            description=text,
            currency="NOK",
            is_credit_note=evaluation.is_credit_note,
            created_by_user_id=user_id,
        )
        voucher = supplier_invoice.transaction
        supplier_invoice_id = supplier_invoice.id
    else:
        only = line_inputs[0]
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=only.type_code,
            occurred_on=booking_date,
            gross_amount=only.gross_amount,
            description=text,
            tax_code=only.tax_code,
            payment_method=PaymentMethod.BANK,
            party_pk=supplier_party_id,
            created_by_user_id=user_id,
            account_number=only.account_number,
            dimension_value_ids=only.dimension_value_ids,
        )

    if agent_key_id is not None:
        voucher.created_via_agent_key_id = agent_key_id

    raw_bytes = await storage.load(mail_doc.storage_key)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=raw_bytes,
        filename=mail_doc.filename,
        uploaded_by_user_id=user_id,
    )

    mail_doc.status = MailDocumentStatus.BOKFORT
    mail_doc.voucher_id = voucher.id
    mail_doc.booked_at = utc_now()
    await db.flush()
    return voucher, supplier_invoice_id


async def run_autopost_batch(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    user_id: int | None,
    agent_key_id: int | None = None,
    source_kind: AutopostSourceKind | None = None,
    ehf_ids: Sequence[int] | None = None,
    mail_ids: Sequence[int] | None = None,
    include_email: bool = True,
    brreg_lookup_fn: parter_warnings.LookupFn | None = None,
    ki_ask_fn: KiAskFn | None = None,
) -> AutopostRunResult:
    """Run opt-in automatic posting across unbooked incoming invoices and log every decision.

    Refuses with :class:`AutopostDisabledError` (HTTP 409) if ``settings.enabled``
    is ``False``: automatic posting never runs unless explicitly switched on.
    """
    settings = await get_settings(db, company=company)
    if not settings.enabled:
        raise AutopostDisabledError(
            "Automatisk bokføring er slått av for dette selskapet. En administrator eller eier "
            "må slå den på under innstillingene først."
        )

    preview = await preview_incoming_batch(
        db,
        storage,
        company=company,
        source_kind=source_kind,
        include_email=include_email,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
    )
    valid_accounts, _, _ = await _load_valid_purchase_accounts_and_tax(db, company)

    ehf_filter = set(ehf_ids) if ehf_ids is not None else None
    mail_filter = set(mail_ids) if mail_ids is not None else None

    entries: list[AutopostAuditEntry] = []
    booked_count = 0
    held_count = 0
    failed_count = 0

    for item in preview.items:
        if (
            item.source_kind is AutopostSourceKind.EHF
            and ehf_filter is not None
            and item.source_id not in ehf_filter
        ):
            continue
        if (
            item.source_kind is AutopostSourceKind.EPOST
            and mail_filter is not None
            and item.source_id not in mail_filter
        ):
            continue

        if not item.eligible:
            reason_text = "; ".join(item.hold_reasons)[:1000]
            entry = AutopostAuditEntry(
                company_id=company.id,
                source_kind=item.source_kind.value,
                source_id=item.source_id,
                supplier_name=item.supplier_name[:255],
                amount_nok=item.amount_nok,
                decision=AutopostDecision.HOLDT_TILBAKE.value,
                confidence=item.confidence,
                coding_source=item.coding_source.value,
                reason=reason_text,
                transaction_pk=None,
                supplier_invoice_id=None,
                matched_rule_id=item.primary_rule_id,
                created_at=utc_now(),
            )
            db.add(entry)
            await db.flush()
            entries.append(entry)
            held_count += 1
            continue

        try:
            async with db.begin_nested():
                if item.source_kind is AutopostSourceKind.EHF:
                    voucher, supplier_invoice_id = await _post_evaluated_ehf(
                        db,
                        storage,
                        company=company,
                        settings=settings,
                        evaluation=item,
                        valid_accounts=valid_accounts,
                        user_id=user_id,
                        agent_key_id=agent_key_id,
                    )
                else:
                    voucher, supplier_invoice_id = await _post_evaluated_mail(
                        db,
                        storage,
                        company=company,
                        settings=settings,
                        evaluation=item,
                        valid_accounts=valid_accounts,
                        user_id=user_id,
                        agent_key_id=agent_key_id,
                    )
        except Exception as exc:
            from myntos.api.errors import is_handled_error, status_for

            if is_handled_error(exc) and status_for(exc) < 500:
                logger.warning(
                    "Autopost refused for company %s %s %s: %s",
                    company.id,
                    item.source_kind.value,
                    item.source_id,
                    type(exc).__name__,
                )
                fail_reason = str(exc).strip()[:1000] or "Kunne ikke bokføre fakturaen automatisk"
            else:
                logger.exception(
                    "Autopost failed unexpectedly for company %s %s %s",
                    company.id,
                    item.source_kind.value,
                    item.source_id,
                )
                fail_reason = "Kunne ikke bokføre fakturaen automatisk på grunn av en systemfeil"
            entry = AutopostAuditEntry(
                company_id=company.id,
                source_kind=item.source_kind.value,
                source_id=item.source_id,
                supplier_name=item.supplier_name[:255],
                amount_nok=item.amount_nok,
                decision=AutopostDecision.FEILET.value,
                confidence=item.confidence,
                coding_source=item.coding_source.value,
                reason=fail_reason,
                transaction_pk=None,
                supplier_invoice_id=None,
                matched_rule_id=item.primary_rule_id,
                created_at=utc_now(),
            )
            db.add(entry)
            await db.flush()
            entries.append(entry)
            failed_count += 1
            continue

        accounts_summary = ", ".join(
            sorted({ln.account_number for ln in item.lines if ln.account_number})
        )
        booked_reason = (
            f"Bokført automatisk som leverandørfaktura (konto 2400 -> {accounts_summary})"
            if supplier_invoice_id is not None
            else f"Bokført automatisk i kontantstrøm (konto {accounts_summary})"
        )[:1000]
        entry = AutopostAuditEntry(
            company_id=company.id,
            source_kind=item.source_kind.value,
            source_id=item.source_id,
            supplier_name=item.supplier_name[:255],
            amount_nok=item.amount_nok,
            decision=AutopostDecision.BOKFORT.value,
            confidence=item.confidence,
            coding_source=item.coding_source.value,
            reason=booked_reason,
            transaction_pk=voucher.id,
            supplier_invoice_id=supplier_invoice_id,
            matched_rule_id=item.primary_rule_id,
            created_at=utc_now(),
        )
        db.add(entry)
        await db.flush()
        entries.append(entry)
        booked_count += 1

    return AutopostRunResult(
        booked_count=booked_count,
        held_count=held_count,
        failed_count=failed_count,
        entries=tuple(entries),
    )


async def list_audit_entries(
    db: AsyncSession,
    *,
    company: Company,
    decision: AutopostDecision | None = None,
    source_kind: AutopostSourceKind | None = None,
    include_email: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> list[AutopostAuditEntry]:
    """List automatic posting audit entries for ``company``, newest first."""
    stmt = select(AutopostAuditEntry).where(AutopostAuditEntry.company_id == company.id)
    if decision is not None:
        stmt = stmt.where(AutopostAuditEntry.decision == decision.value)
    if not include_email:
        stmt = stmt.where(AutopostAuditEntry.source_kind != AutopostSourceKind.EPOST.value)
    if source_kind is not None:
        stmt = stmt.where(AutopostAuditEntry.source_kind == source_kind.value)
    stmt = (
        stmt.order_by(AutopostAuditEntry.created_at.desc(), AutopostAuditEntry.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(await db.scalars(stmt))
