"""Transactional batch posting and audit trail for automatic incoming invoice posting."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.identity import pitr_ledger
from myntos.domain.ledger import bankkonto, cashflow, landbruk, parties
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidOrgnrError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Party,
    PartyType,
    Transaction,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.mottak import parser as email_parser
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak.autopost_models import (
    AutopostAuditEntry,
    AutopostDecision,
    AutopostSettings,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.mottak.errors import MailDocumentAlreadyBookedError
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol._incoming_attachments import (
    link_prepared_ehf_attachments,
    prepare_incoming_ehf_attachments,
)
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.storage.base import DocumentStorage

from .evaluation import preview_incoming_batch
from .gates import (
    _find_duplicate_reason,
    _load_valid_purchase_accounts_and_tax,
    _lock_phase2_company_and_mail_trust,
    _phase2_drift_reason,
)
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

    cleaned_name = email_parser._clean_single_line(supplier_name, limit=255) or "Ukjent leverandør"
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
    *,
    company: Company,
    settings: AutopostSettings,
    evaluation: IncomingEvaluation,
    valid_accounts: dict[str, Account],
    prepared_attachments: Sequence[bilag_service.PreparedAttachment],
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
        .execution_options(populate_existing=True)
    )
    if ehf_doc is None or (
        ehf_doc.status is not IncomingStatus.NY
        and not (
            ehf_doc.status is IncomingStatus.BOKFORT
            and await voucher_state.is_voucher_reversed(
                db, company_id=company.id, voucher_id=ehf_doc.voucher_id
            )
        )
    ):
        raise MailDocumentAlreadyBookedError("e-fakturaen er allerede behandlet")

    assert evaluation.invoice_date is not None  # noqa: S101 - checked by safety gate
    booking_date = evaluation.invoice_date
    kind = "kreditnota" if evaluation.is_credit_note else "faktura"
    cleaned_seller_name = (
        email_parser._clean_single_line(ehf_doc.seller_name, limit=255) or "Ukjent leverandør"
    )
    cleaned_invoice_no = (
        email_parser._clean_single_line(ehf_doc.invoice_number, limit=128)
        or (evaluation.invoice_number or "").strip()
    )
    cleaned_payment_ref = (
        email_parser._clean_single_line(ehf_doc.payment_reference, limit=64) or None
    )
    voucher_desc = (
        email_parser._clean_single_line(
            f"{cleaned_seller_name}, {kind} {cleaned_invoice_no}", limit=255
        )
        or f"EHF #{ehf_doc.id}"
    )
    supplier_party_id = await _resolve_or_create_supplier_party(
        db,
        company=company,
        supplier_name=cleaned_seller_name,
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
            invoice_number=cleaned_invoice_no,
            invoice_date=booking_date,
            due_date=resolved_due,
            lines=line_inputs,
            description=voucher_desc,
            payment_reference=cleaned_payment_ref,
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

    await link_prepared_ehf_attachments(
        db,
        company=company,
        voucher=voucher,
        prepared=prepared_attachments,
        uploaded_by_user_id=user_id,
    )

    ehf_doc.status = IncomingStatus.BOKFORT
    ehf_doc.voucher_id = voucher.id
    ehf_doc.booked_at = utc_now()
    await db.flush()
    return voucher, supplier_invoice_id


async def _post_evaluated_mail(
    db: AsyncSession,
    *,
    company: Company,
    settings: AutopostSettings,
    evaluation: IncomingEvaluation,
    valid_accounts: dict[str, Account],
    prepared_attachment: bilag_service.PreparedAttachment,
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
        .execution_options(populate_existing=True)
    )
    if mail_doc is None or (
        mail_doc.status is not MailDocumentStatus.NY
        and not (
            mail_doc.status is MailDocumentStatus.BOKFORT
            and await voucher_state.is_voucher_reversed(
                db, company_id=company.id, voucher_id=mail_doc.voucher_id
            )
        )
    ):
        raise MailDocumentAlreadyBookedError("e-postfakturaen er allerede behandlet")

    assert evaluation.invoice_date is not None  # noqa: S101 - checked by safety gate
    booking_date = evaluation.invoice_date
    line_inputs = _build_supplier_lines(company, evaluation, valid_accounts)
    text = (
        email_parser._clean_single_line(
            mail_doc.subject or evaluation.lines[0].description or mail_doc.filename,
            limit=255,
        )
        or f"Bilag #{mail_doc.id}"
    )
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

    await bilag_service.link_prepared_attachment(
        db,
        company=company,
        transaction=voucher,
        prepared=prepared_attachment,
        uploaded_by_user_id=user_id,
    )

    mail_doc.status = MailDocumentStatus.BOKFORT
    mail_doc.voucher_id = voucher.id
    mail_doc.booked_at = utc_now()
    await db.flush()
    return voucher, supplier_invoice_id


async def _record_audit_entry(
    db: AsyncSession,
    *,
    company_id: int,
    item: IncomingEvaluation,
    decision: AutopostDecision,
    reason: str,
    matched_rule_id: int | None,
    transaction_pk: int | None = None,
    supplier_invoice_id: int | None = None,
) -> AutopostAuditEntry:
    entry = AutopostAuditEntry(
        company_id=company_id,
        source_kind=item.source_kind.value,
        source_id=item.source_id,
        supplier_name=item.supplier_name[:255],
        amount_nok=item.amount_nok,
        decision=decision.value,
        confidence=item.confidence,
        coding_source=item.coding_source.value,
        reason=reason[:1000],
        transaction_pk=transaction_pk,
        supplier_invoice_id=supplier_invoice_id,
        matched_rule_id=matched_rule_id,
        created_at=utc_now(),
    )
    db.add(entry)
    await db.flush()
    return entry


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
    commit: bool = False,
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

    if ehf_ids is not None and mail_ids is None:
        mail_ids = ()
    elif mail_ids is not None and ehf_ids is None:
        ehf_ids = ()

    initial_require_vat_reg = bool(settings.require_vat_registered_supplier)
    preview = await preview_incoming_batch(
        db,
        storage,
        company=company,
        source_kind=source_kind,
        ehf_ids=ehf_ids,
        mail_ids=mail_ids,
        include_email=include_email,
        brreg_lookup_fn=brreg_lookup_fn,
        ki_ask_fn=ki_ask_fn,
    )

    ehf_filter = set(ehf_ids) if ehf_ids is not None else None
    mail_filter = set(mail_ids) if mail_ids is not None else None

    selected_items: list[IncomingEvaluation] = [
        item
        for item in preview.items
        if not (
            (
                item.source_kind is AutopostSourceKind.EHF
                and ehf_filter is not None
                and item.source_id not in ehf_filter
            )
            or (
                item.source_kind is AutopostSourceKind.EPOST
                and mail_filter is not None
                and item.source_id not in mail_filter
            )
        )
    ]
    eligible_ehf_ids = sorted(
        {
            item.source_id
            for item in selected_items
            if item.eligible and item.source_kind is AutopostSourceKind.EHF
        }
    )
    eligible_mail_ids = sorted(
        {
            item.source_id
            for item in selected_items
            if item.eligible and item.source_kind is AutopostSourceKind.EPOST
        }
    )

    # Phase 1: pre-load source rows read-only, release DB, and pre-upload all R2
    # attachments OUTSIDE FOR UPDATE locks so zero row/journal locks span storage I/O.
    pre_ehf_by_id: dict[int, PeppolIncomingDocument] = {}
    if eligible_ehf_ids:
        reopened_ehf = await voucher_state.reversed_booked_peppol_vouchers(
            db, company_id=company.id
        )
        pre_ehf_stmt = voucher_state.apply_status_filter(
            select(PeppolIncomingDocument).where(
                PeppolIncomingDocument.company_id == company.id,
                PeppolIncomingDocument.id.in_(eligible_ehf_ids),
            ),
            PeppolIncomingDocument,
            status=IncomingStatus.NY,
            ny_status=IncomingStatus.NY,
            bokfort_status=IncomingStatus.BOKFORT,
            reopened_vids=reopened_ehf,
        )
        pre_ehf_rows = list(await db.scalars(pre_ehf_stmt))
        pre_ehf_by_id = {row.id: row for row in pre_ehf_rows}

    pre_mail_meta: dict[int, tuple[str, str]] = {}
    pre_mail_sha_by_id: dict[int, str] = {}
    if eligible_mail_ids:
        reopened_mail = await voucher_state.reversed_booked_mail_vouchers(db, company_id=company.id)
        pre_mail_stmt = voucher_state.apply_status_filter(
            select(IncomingMailDocument).where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.id.in_(eligible_mail_ids),
            ),
            IncomingMailDocument,
            status=MailDocumentStatus.NY,
            ny_status=MailDocumentStatus.NY,
            bokfort_status=MailDocumentStatus.BOKFORT,
            reopened_vids=reopened_mail,
        )
        pre_mail_rows = list(await db.scalars(pre_mail_stmt))
        pre_mail_meta = {row.id: (row.storage_key, row.filename) for row in pre_mail_rows}
        pre_mail_sha_by_id = {row.id: row.sha256 for row in pre_mail_rows if row.sha256}

    prepared_ehf_by_id: dict[int, list[bilag_service.PreparedAttachment]] = {}
    prepared_mail_by_id: dict[int, bilag_service.PreparedAttachment] = {}
    preupload_errors: dict[tuple[AutopostSourceKind, int], Exception] = {}
    all_preuploaded_keys: list[str] = []
    if pre_ehf_by_id or pre_mail_meta:
        await release_db_before_io(db)
        try:
            for eid in eligible_ehf_ids:
                pre_ehf = pre_ehf_by_id.get(eid)
                if pre_ehf is None:
                    continue
                try:
                    pre_atts = await prepare_incoming_ehf_attachments(storage, document=pre_ehf)
                except Exception as exc:
                    preupload_errors[(AutopostSourceKind.EHF, eid)] = exc
                    continue
                prepared_ehf_by_id[eid] = pre_atts
                all_preuploaded_keys.extend(a.storage_key for a in pre_atts)
            for mid in eligible_mail_ids:
                meta = pre_mail_meta.get(mid)
                if meta is None:
                    continue
                storage_key, filename = meta
                try:
                    raw_bytes = await storage.load(storage_key)
                    pre_att = await bilag_service.prepare_attachment(
                        storage, content=raw_bytes, filename=filename
                    )
                except Exception as exc:
                    preupload_errors[(AutopostSourceKind.EPOST, mid)] = exc
                    continue
                prepared_mail_by_id[mid] = pre_att
                all_preuploaded_keys.append(pre_att.storage_key)
        except BaseException:
            await bilag_service.cleanup_orphan_blobs(db, storage, all_preuploaded_keys)
            raise

    # Phase 2: lock/reload AutopostSettings FOR SHARE, then pre-lock target
    # documents, matched supplier Party rows, and FinancialYear rows in
    # canonical ascending order BEFORE the first voucher write so multi-row
    # savepoints cannot deadlock AB-BA with Journal(KJOP).
    used_keys: set[str] = set()
    entries: list[AutopostAuditEntry] = []
    booked_count = 0
    held_count = 0
    failed_count = 0
    committed = False
    try:
        (
            company,
            fresh_member_emails,
            fresh_allowed_senders,
        ) = await _lock_phase2_company_and_mail_trust(
            db, company=company, has_eligible_mail=bool(eligible_mail_ids)
        )
        fresh_settings = await db.scalar(
            select(AutopostSettings)
            .where(AutopostSettings.company_id == company.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if fresh_settings is None or not fresh_settings.enabled:
            raise AutopostDisabledError(
                "Automatisk bokføring er slått av for dette selskapet. En administrator eller eier "
                "må slå den på under innstillingene først."
            )
        settings = fresh_settings
        referenced_rule_ids = sorted(
            {
                rid
                for item in selected_items
                for rid in (item.primary_rule_id, *(ln.matched_rule_id for ln in item.lines))
                if rid is not None
            }
        )
        locked_rules_by_id: dict[int, SupplierCodingRule] = {}
        if referenced_rule_ids:
            rule_stmt = (
                select(SupplierCodingRule)
                .where(
                    SupplierCodingRule.company_id == company.id,
                    SupplierCodingRule.id.in_(referenced_rule_ids),
                )
                .order_by(SupplierCodingRule.id.asc())
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
            locked_rules_by_id = {rule.id: rule for rule in await db.scalars(rule_stmt)}
        (
            valid_accounts,
            valid_tax_codes,
            active_dim_ids,
        ) = await _load_valid_purchase_accounts_and_tax(db, company)

        if eligible_ehf_ids:
            await db.scalars(
                select(PeppolIncomingDocument)
                .where(
                    PeppolIncomingDocument.company_id == company.id,
                    PeppolIncomingDocument.id.in_(eligible_ehf_ids),
                )
                .order_by(PeppolIncomingDocument.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        locked_mail_by_id: dict[int, IncomingMailDocument] = {}
        if eligible_mail_ids:
            mail_lock_stmt = (
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.id.in_(eligible_mail_ids),
                )
                .order_by(IncomingMailDocument.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            locked_mail_by_id = {row.id: row for row in await db.scalars(mail_lock_stmt)}

        eligible_items = [item for item in selected_items if item.eligible]
        if eligible_items:
            supplier_orgnrs = sorted(
                {
                    norm
                    for item in eligible_items
                    if (norm := _clean_orgnr_for_match(item.supplier_orgnr))
                }
                | {
                    norm
                    for doc in pre_ehf_by_id.values()
                    if (norm := _clean_orgnr_for_match(doc.seller_orgnr))
                }
            )
            supplier_names_lower = sorted(
                {
                    (item.supplier_name.strip() or "Ukjent leverandør").lower()
                    for item in eligible_items
                }
                | {
                    (doc.seller_name.strip() or "Ukjent leverandør").lower()
                    for doc in pre_ehf_by_id.values()
                }
            )
            party_filters = []
            if supplier_orgnrs:
                party_filters.append(Party.orgnr.in_(supplier_orgnrs))
            if supplier_names_lower:
                party_filters.append(func.lower(Party.name).in_(supplier_names_lower))
            if party_filters:
                await db.scalars(
                    select(Party)
                    .where(
                        Party.company_id == company.id,
                        Party.party_type == PartyType.LEVERANDOR,
                        or_(*party_filters),
                    )
                    .order_by(Party.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            eligible_years = sorted(
                {item.invoice_date.year for item in eligible_items if item.invoice_date is not None}
            )
            if eligible_years:
                await db.scalars(
                    select(FinancialYear)
                    .where(
                        FinancialYear.company_id == company.id,
                        FinancialYear.year.in_(eligible_years),
                    )
                    .order_by(FinancialYear.year.asc())
                    .with_for_update(read=True)
                    .execution_options(populate_existing=True)
                )

        for item in selected_items:
            safe_rule_id = (
                item.primary_rule_id if item.primary_rule_id in locked_rules_by_id else None
            )
            if not item.eligible:
                entries.append(
                    await _record_audit_entry(
                        db,
                        company_id=company.id,
                        item=item,
                        decision=AutopostDecision.HOLDT_TILBAKE,
                        reason="; ".join(item.hold_reasons),
                        matched_rule_id=safe_rule_id,
                    )
                )
                held_count += 1
                continue

            drift_reason = _phase2_drift_reason(
                item=item,
                settings=settings,
                initial_require_vat_reg=initial_require_vat_reg,
                valid_accounts=valid_accounts,
                valid_tax_codes=valid_tax_codes,
                active_dim_ids=active_dim_ids,
                locked_rules_by_id=locked_rules_by_id,
                company=company,
                mail_doc=locked_mail_by_id.get(item.source_id),
                member_emails=fresh_member_emails,
                allowed_senders=fresh_allowed_senders,
            )
            if drift_reason is not None:
                entries.append(
                    await _record_audit_entry(
                        db,
                        company_id=company.id,
                        item=item,
                        decision=AutopostDecision.HOLDT_TILBAKE,
                        reason=drift_reason,
                        matched_rule_id=safe_rule_id,
                    )
                )
                held_count += 1
                continue

            # Re-check duplicates under Phase 2 locks so two copies of the same
            # invoice in one batch (e.g. EHF + emailed PDF or cash-flow mode) or
            # a concurrent manual booking during Phase 1 never double-posts.
            fresh_dup_reason = await _find_duplicate_reason(
                db,
                company=company,
                supplier_orgnr=item.supplier_orgnr,
                supplier_name=item.supplier_name,
                invoice_number=item.invoice_number,
                invoice_date=item.invoice_date,
                amount_nok=item.amount_nok,
            )
            if fresh_dup_reason is None and item.source_kind is AutopostSourceKind.EPOST:
                mail_sha = pre_mail_sha_by_id.get(item.source_id)
                if mail_sha:
                    dup_files = await bilag_service.find_duplicate_attachments(
                        db, company=company, digests=[mail_sha]
                    )
                    if dup_files:
                        fresh_dup_reason = (
                            "Mulig duplikat: nøyaktig samme fil er allerede vedlagt bilag "
                            f"{dup_files[0].voucher_no}"
                        )
            if fresh_dup_reason is not None:
                entries.append(
                    await _record_audit_entry(
                        db,
                        company_id=company.id,
                        item=item,
                        decision=AutopostDecision.HOLDT_TILBAKE,
                        reason=fresh_dup_reason,
                        matched_rule_id=safe_rule_id,
                    )
                )
                held_count += 1
                continue

            item_keys: list[str] = []
            try:
                pre_err = preupload_errors.get((item.source_kind, item.source_id))
                if pre_err is not None:
                    raise pre_err
                async with db.begin_nested():
                    if item.source_kind is AutopostSourceKind.EHF:
                        pre_ehf_atts = prepared_ehf_by_id.get(item.source_id)
                        if pre_ehf_atts is None:
                            raise MailDocumentAlreadyBookedError(
                                "e-fakturaen er allerede behandlet"
                            )
                        item_keys = [a.storage_key for a in pre_ehf_atts]
                        voucher, supplier_invoice_id = await _post_evaluated_ehf(
                            db,
                            company=company,
                            settings=settings,
                            evaluation=item,
                            valid_accounts=valid_accounts,
                            prepared_attachments=pre_ehf_atts,
                            user_id=user_id,
                            agent_key_id=agent_key_id,
                        )
                    else:
                        pre_mail_att = prepared_mail_by_id.get(item.source_id)
                        if pre_mail_att is None:
                            raise MailDocumentAlreadyBookedError(
                                "e-postfakturaen er allerede behandlet"
                            )
                        item_keys = [pre_mail_att.storage_key]
                        voucher, supplier_invoice_id = await _post_evaluated_mail(
                            db,
                            company=company,
                            settings=settings,
                            evaluation=item,
                            valid_accounts=valid_accounts,
                            prepared_attachment=pre_mail_att,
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
                    fail_reason = str(exc).strip() or "Kunne ikke bokføre fakturaen automatisk"
                else:
                    logger.exception(
                        "Autopost failed unexpectedly for company %s %s %s",
                        company.id,
                        item.source_kind.value,
                        item.source_id,
                    )
                    fail_reason = (
                        "Kunne ikke bokføre fakturaen automatisk på grunn av en systemfeil"
                    )
                entries.append(
                    await _record_audit_entry(
                        db,
                        company_id=company.id,
                        item=item,
                        decision=AutopostDecision.FEILET,
                        reason=fail_reason,
                        matched_rule_id=safe_rule_id,
                    )
                )
                failed_count += 1
                continue

            used_keys.update(item_keys)
            accounts_summary = ", ".join(
                sorted({ln.account_number for ln in item.lines if ln.account_number})
            )
            booked_reason = (
                f"Bokført automatisk som leverandørfaktura (konto 2400 -> {accounts_summary})"
                if supplier_invoice_id is not None
                else f"Bokført automatisk i kontantstrøm (konto {accounts_summary})"
            )
            entries.append(
                await _record_audit_entry(
                    db,
                    company_id=company.id,
                    item=item,
                    decision=AutopostDecision.BOKFORT,
                    reason=booked_reason,
                    matched_rule_id=safe_rule_id,
                    transaction_pk=voucher.id,
                    supplier_invoice_id=supplier_invoice_id,
                )
            )
            booked_count += 1

        if commit and not db.in_nested_transaction():

            async def _commit_batch() -> None:
                nonlocal committed
                await db.commit()
                committed = True

            await run_uninterruptible(_commit_batch())
    except BaseException:
        if all_preuploaded_keys:
            if not committed:
                await bilag_service.cleanup_orphan_blobs(db, storage, all_preuploaded_keys)
            else:
                unused_after_commit = tuple(k for k in all_preuploaded_keys if k not in used_keys)
                if unused_after_commit:
                    await bilag_service.cleanup_orphan_blobs(db, storage, unused_after_commit)
        raise

    unused_keys = tuple(key for key in all_preuploaded_keys if key not in used_keys)
    if unused_keys:

        async def _delete_unused_autopost_blobs() -> None:
            for key in unused_keys:
                try:
                    await storage.delete(key)
                except Exception:
                    logger.warning("Could not delete unused autopost blob %s", key, exc_info=True)

        if committed:
            await _delete_unused_autopost_blobs()
        else:
            pitr_ledger.schedule_post_commit(db, _delete_unused_autopost_blobs)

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
