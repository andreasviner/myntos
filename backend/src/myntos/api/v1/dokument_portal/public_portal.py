"""Public customer portal routes (unauthenticated token links; closed to agent keys)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response

from myntos.api.deps import DbSession, Storage
from myntos.api.files import file_response
from myntos.auth import rate_limit
from myntos.domain.faktura import portal as portal_service

from .helpers import _public_view_response
from .schemas import _MAX_PG_INT32, PublicDocumentResponse, PublicQuoteRespondRequest

AttachmentIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]

public_router = APIRouter(
    tags=["vis_dokument"],
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)


@public_router.get(
    "/vis-dokument/{token}",
    summary="Read a shared invoice or quote via customer portal token",
)
async def get_shared_document(
    token: str,
    db: DbSession,
) -> PublicDocumentResponse:
    """Public customer-facing portal endpoint resolving an opaque 256-bit share link token
    (looked up via SHA-256 hash) for an invoice or quote.

    Records customer read receipts (``first_viewed_at``, ``last_viewed_at``, ``view_count``)
    and returns a sanitized payload containing seller contact details, buyer block, line items,
    VAT subtotals, totals, and (for invoices) payment status, KID, and bank account without
    exposing any internal company data. Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found`` for unknown tokens; 400 ``share_link_inactive``
    for expired or revoked links.
    """
    view = await portal_service.get_public_document(db, token, record_view=True)
    return _public_view_response(view)


@public_router.get(
    "/vis-dokument/{token}/pdf",
    summary="Download the PDF of a shared invoice or quote",
)
async def download_shared_pdf(
    token: str,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Stream the printable A4 PDF for an active customer portal share link (invoice or quote).

    Served with strict download headers (``X-Content-Type-Options: nosniff`` and sandboxed
    CSP). Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found`` for unknown tokens; 400 ``share_link_inactive``
    for expired or revoked links.
    """
    pdf_bytes, filename = await portal_service.get_public_document_pdf(db, storage, token)
    return file_response(pdf_bytes, media_type="application/pdf", filename=filename)


@public_router.get(
    "/vis-dokument/{token}/vedlegg/{attachment_id}",
    summary="Download a supplementary attachment on a shared invoice",
)
async def download_shared_vedlegg(
    token: str,
    attachment_id: AttachmentIdPath,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download one supplementary attachment (timesheet, specification, contract) belonging
    strictly to the invoice referenced by an active customer share token.

    Unauthenticated customer portal route; not for API keys. Refusals: 404 for unknown token
    or mismatched attachment id; 400 ``share_link_inactive`` if the share link is expired or
    revoked.
    """
    content, filename, content_type = await portal_service.get_public_extra_attachment(
        db, storage, token, attachment_id
    )
    return file_response(content, media_type=content_type, filename=filename)


@public_router.post(
    "/vis-dokument/{token}/svar",
    summary="Accept or decline a shared quote via customer portal",
)
async def respond_shared_quote(
    token: str,
    payload: PublicQuoteRespondRequest,
    db: DbSession,
) -> PublicDocumentResponse:
    """Record a customer's decision to accept (``aksepter``) or decline (``avsla`` / ``avslå``)
    an open quote (tilbud) directly from the public customer portal ``/vis-dokument/``.

    Atomically updates ``Quote.status`` to ``akseptert`` or ``avslatt`` along with the
    customer's signer name, timestamp, and optional decline comment on the share link.
    Acceptance (``aksepter``) strictly requires ``expected_fingerprint`` matching the
    ``content_fingerprint`` returned by ``GET /api/v1/vis-dokument/{token}`` so a quote
    modified after loading can never be accepted silently via the API.
    Unauthenticated customer portal route; not for API keys.

    Refusals: 404 ``share_link_not_found``; 400 ``share_link_inactive`` if expired/revoked;
    409 ``quote_response_not_allowed`` if the link is an invoice, expired, already decided,
    or if ``expected_fingerprint`` is missing or stale on acceptance;
    422 ``invalid_portal_request`` if signer name is blank.
    """
    view = await portal_service.respond_to_public_quote(
        db,
        token,
        action=payload.action,
        signer_name=payload.signer_name,
        comment=payload.comment,
        expected_fingerprint=payload.expected_fingerprint,
    )
    return _public_view_response(view)
