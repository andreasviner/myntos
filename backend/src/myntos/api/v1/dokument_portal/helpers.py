"""Shared serializers for customer document portal, email logs, groups, and purreplan."""

from __future__ import annotations

from myntos.core.clock import as_utc, utc_now
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura.portal import PublicDocumentView
from myntos.domain.faktura.portal_delivery import decode_staged_purring_ref_id
from myntos.domain.faktura.portal_models import (
    CustomerGroup,
    DocumentEmailLog,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)

from .schemas import (
    AutoPurringPlanResponse,
    CustomerGroupMemberResponse,
    CustomerGroupResponse,
    DocumentEmailLogResponse,
    InvoiceExtraAttachmentResponse,
    PublicBuyerResponse,
    PublicDocumentResponse,
    PublicExtraAttachmentResponse,
    PublicLineResponse,
    PublicSellerResponse,
    PublicSubtotalResponse,
    ShareLinkResponse,
)


def _link_is_active(link: DocumentShareLink) -> bool:
    if link.revoked_at is not None:
        return False
    return not (link.expires_at is not None and as_utc(link.expires_at) < utc_now())


def _share_link_response(link: DocumentShareLink) -> ShareLinkResponse:
    doc_number: str | None = None
    buyer_name: str | None = None
    if link.document_kind is ShareDocumentKind.FAKTURA and link.sales_document is not None:
        doc_number = link.sales_document.document_number
        buyer_name = link.sales_document.buyer_name
    elif link.document_kind is ShareDocumentKind.TILBUD and link.quote is not None:
        doc_number = link.quote.quote_number
        buyer_name = link.quote.buyer_name
    return ShareLinkResponse(
        id=link.id,
        company_id=link.company_id,
        document_kind=link.document_kind,
        sales_document_id=link.sales_document_id,
        quote_id=link.quote_id,
        document_number=doc_number,
        buyer_name=buyer_name,
        expires_at=as_utc(link.expires_at) if link.expires_at is not None else None,
        revoked_at=as_utc(link.revoked_at) if link.revoked_at is not None else None,
        is_active=_link_is_active(link),
        first_viewed_at=(
            as_utc(link.first_viewed_at) if link.first_viewed_at is not None else None
        ),
        last_viewed_at=(as_utc(link.last_viewed_at) if link.last_viewed_at is not None else None),
        view_count=link.view_count,
        accepted_by_name=link.accepted_by_name,
        accepted_at=as_utc(link.accepted_at) if link.accepted_at is not None else None,
        declined_reason=link.declined_reason,
        created_at=as_utc(link.created_at),
    )


def _public_view_response(view: PublicDocumentView) -> PublicDocumentResponse:
    return PublicDocumentResponse(
        document_kind=view.document_kind,
        document_number=view.document_number,
        document_subtitle=view.document_subtitle,
        status=view.status,
        language=view.language,
        currency_code=view.currency_code,
        issue_date=view.issue_date,
        delivery_date=view.delivery_date,
        due_date=view.due_date,
        valid_until=view.valid_until,
        order_reference=view.order_reference,
        note=view.note,
        intro_text=view.intro_text,
        terms_text=view.terms_text,
        seller=PublicSellerResponse(
            name=view.seller.name,
            orgnr=view.seller.orgnr,
            address_line=view.seller.address_line,
            postal_code=view.seller.postal_code,
            city=view.seller.city,
            country=view.seller.country,
            vat_registered=view.seller.vat_registered,
            in_foretaksregisteret=view.seller.in_foretaksregisteret,
            email=view.seller.email,
            phone=view.seller.phone,
            website=view.seller.website,
        ),
        buyer=PublicBuyerResponse(
            name=view.buyer.name,
            orgnr=view.buyer.orgnr,
            address_line=view.buyer.address_line,
            postal_code=view.buyer.postal_code,
            city=view.buyer.city,
            country=view.buyer.country,
            buyer_reference=view.buyer.buyer_reference,
        ),
        lines=[
            PublicLineResponse(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                tax_rate_percent=line.tax_rate_percent,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in view.lines
        ],
        subtotals=[
            PublicSubtotalResponse(
                category=sub.category,
                rate_percent=sub.rate_percent,
                reason=sub.reason,
                taxable_amount=sub.taxable_amount,
                tax_amount=sub.tax_amount,
            )
            for sub in view.subtotals
        ],
        net_total=view.net_total,
        vat_total=view.vat_total,
        gross_total=view.gross_total,
        payment_status=view.payment_status,
        paid_amount=view.paid_amount,
        outstanding_amount=view.outstanding_amount,
        seller_bank_account=view.seller_bank_account,
        seller_iban=view.seller_iban,
        seller_bic=view.seller_bic,
        payment_reference=view.payment_reference,
        can_respond=view.can_respond,
        is_expired=view.is_expired,
        content_fingerprint=view.content_fingerprint,
        accepted_by_name=view.accepted_by_name,
        accepted_at=view.accepted_at,
        declined_reason=view.declined_reason,
        view_count=view.view_count,
        first_viewed_at=view.first_viewed_at,
        last_viewed_at=view.last_viewed_at,
        extra_attachments=[
            PublicExtraAttachmentResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=att.size_bytes,
            )
            for att in view.extra_attachments
        ],
    )


def _email_log_response(log: DocumentEmailLog) -> DocumentEmailLogResponse:
    # Unlinked staged auto-purring rows store negative stage-scoped or legacy sentinel
    # IDs internally so they never collide with positive ``InvoiceReminder.id``.
    staged_doc_id, _ = decode_staged_purring_ref_id(log.document_ref_id)
    is_staged = staged_doc_id is not None
    return DocumentEmailLogResponse(
        id=log.id,
        company_id=log.company_id,
        document_kind=log.document_kind,
        document_ref_id=None if is_staged else log.document_ref_id,
        staged_sales_document_id=staged_doc_id,
        recipient_email=log.recipient_email,
        subject=log.subject,
        status=log.status,
        error_message=log.error_message,
        sent_at=as_utc(log.sent_at),
    )


def _extra_attachment_response(att: InvoiceExtraAttachment) -> InvoiceExtraAttachmentResponse:
    return InvoiceExtraAttachmentResponse(
        id=att.id,
        company_id=att.company_id,
        sales_document_id=att.sales_document_id,
        filename=att.filename,
        content_type=att.content_type,
        size_bytes=att.size_bytes,
        sha256=att.sha256,
        description=att.description,
        ehf_compatible=portal_service.is_ehf_compatible_type(att.content_type),
        included_in_ehf=att.included_in_ehf,
        created_at=as_utc(att.created_at),
    )


def _group_response(group: CustomerGroup) -> CustomerGroupResponse:
    members = sorted(
        group.members,
        key=lambda m: (m.party.name.lower(), m.party_id),
    )
    return CustomerGroupResponse(
        id=group.id,
        company_id=group.company_id,
        name=group.name,
        description=group.description,
        default_payment_terms_days=group.default_payment_terms_days,
        member_count=len(members),
        members=[
            CustomerGroupMemberResponse(
                party_id=m.party_id,
                party_code=m.party.party_id,
                name=m.party.name,
                orgnr=m.party.orgnr,
                is_business=m.party.is_business,
                city=m.party.city,
                added_at=as_utc(m.added_at),
            )
            for m in members
        ],
        created_at=as_utc(group.created_at),
        updated_at=as_utc(group.updated_at),
    )


def _plan_response(view: mass_service.AutoPurringPlanView) -> AutoPurringPlanResponse:
    return AutoPurringPlanResponse(
        company_id=view.company_id,
        enabled=view.enabled,
        reminder_days_after_due=view.reminder_days_after_due,
        purring_days_after_due=view.purring_days_after_due,
        inkassovarsel_days_after_due=view.inkassovarsel_days_after_due,
        include_default_interest=view.include_default_interest,
        auto_email_via_eea=view.auto_email_via_eea,
        updated_at=view.updated_at,
    )
