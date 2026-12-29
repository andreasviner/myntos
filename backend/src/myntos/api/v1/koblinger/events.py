"""Company-scoped routes for reviewing, previewing, and booking synced commerce events."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.api.v1.koblinger._auth_guards import MAX_PG_INT32, EventIdPath
from myntos.api.v1.koblinger.schemas import (
    BookAllEventsRequest,
    BookedOppgjorResponse,
    BulkBookEventsResponse,
    CanonicalBookingPreviewResponse,
    CommerceEventListResponse,
    CommerceEventSummaryResponse,
    EventBookingOverridesRequest,
    bulk_book_response,
    event_summary_response,
    preview_response,
)
from myntos.api.v1.oppgjor import _booked_response
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger.adapters import ADAPTERS_BY_SLUG
from myntos.domain.koblinger.booking import (
    BookingOverrides,
    book_commerce_event,
    plan_canonical_voucher,
)

router = APIRouter(tags=["tilkoblinger"])


def _provider_label(slug: str) -> str:
    adapter = ADAPTERS_BY_SLUG.get(slug)
    return adapter.manifest.name if adapter is not None else slug


def _to_overrides(payload: EventBookingOverridesRequest | None) -> BookingOverrides:
    if payload is None:
        return BookingOverrides()
    return BookingOverrides(
        tax_code_overrides=dict(payload.tax_code_overrides),
        default_tax_code=payload.default_tax_code,
        income_account=payload.income_account,
        payout_account=payload.payout_account,
        fee_account=payload.fee_account,
        use_clearing_account=payload.use_clearing_account,
        description=payload.description,
    )


@router.get(
    "/companies/{company_id}/koblinger/hendelser",
    response_model=CommerceEventListResponse,
    openapi_extra=KEY_READ,
)
async def list_synced_events(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        str,
        Query(
            alias="status",
            max_length=32,
            description=(
                "Filter by status: open (pending + needs_review + error), "
                "pending, needs_review, booked, ignored, or all."
            ),
        ),
    ] = "open",
    connection_id: Annotated[int | None, Query(ge=1, le=MAX_PG_INT32)] = None,
    provider: Annotated[str | None, Query(max_length=40)] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> CommerceEventListResponse:
    """List synced settlements and daily sales (synkroniserte oppgjør) for the company.

    Returns per-status counts (``pending``, ``needs_review``, ``booked``, ``ignored``)
    and event summaries ready for review on ``/oppgjor/``.

    Requires ``ledger:read``. Callable with a ``read`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    events, counts = await koblinger_service.list_events(
        db,
        company=context.company,
        status_filter=status_filter,
        connection_id=connection_id,
        provider=provider,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
    )
    return CommerceEventListResponse(
        company_id=context.company.id,
        counts=counts,
        events=[
            event_summary_response(ev, provider_name=_provider_label(ev.provider)) for ev in events
        ],
    )


@router.get(
    "/companies/{company_id}/koblinger/hendelser/{event_id}",
    response_model=CommerceEventSummaryResponse,
    openapi_extra=KEY_READ,
)
async def get_synced_event(
    event_id: EventIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> CommerceEventSummaryResponse:
    """Fetch metadata and warnings for one synced settlement or daily-sales event.

    Requires ``ledger:read``. Callable with a ``read`` agent key. Returns 404 when
    ``event_id`` does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    ev, _ = await koblinger_service.get_event(db, company=context.company, event_id=event_id)
    return event_summary_response(ev, provider_name=_provider_label(ev.provider))


@router.post(
    "/companies/{company_id}/koblinger/hendelser/{event_id}/forhandsvis",
    response_model=CanonicalBookingPreviewResponse,
    openapi_extra=KEY_PREVIEW,
)
async def preview_synced_event(
    event_id: EventIdPath,
    context: CurrentCompany,
    db: DbSession,
    payload: EventBookingOverridesRequest | None = None,
) -> CanonicalBookingPreviewResponse:
    """Preview the exact balanced Debit/Credit voucher lines for a synced commerce event.

    Writes nothing to the database. Accepts optional per-line ``tax_code_overrides``
    or payout-account overrides so you can resolve ambiguous VAT lines and inspect
    exact MVA splits before booking.

    Requires ``ledger:read``. Callable with a ``write`` agent key (preview route; stores nothing).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    ev, conn = await koblinger_service.get_event(db, company=context.company, event_id=event_id)
    preview, _, _ = await plan_canonical_voucher(
        db,
        context.company,
        ev,
        config=conn.config_json or {},
        overrides=_to_overrides(payload),
        for_booking=False,
    )
    return preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/koblinger/hendelser/{event_id}/bokfor",
    response_model=BookedOppgjorResponse,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre synkronisert oppgjør"),
)
async def book_synced_event(
    event_id: EventIdPath,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: EventBookingOverridesRequest | None = None,
) -> BookedOppgjorResponse:
    """Book one synced settlement or daily-sales event as an immutable voucher in journal ``BILAG``.

    Always preview first with ``POST .../hendelser/{event_id}/forhandsvis`` and show
    any VAT confirmation prompts or warnings to the user. Refuses with 409
    ``connector_event_already_booked`` if already booked, or 400
    ``connector_event_needs_review`` if required VAT codes are unconfirmed.

    Requires ``ledger:write``. Needs ``post`` scope for agent keys (may return 202
    ``approval_pending``).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    ev, conn = await koblinger_service.get_event(db, company=context.company, event_id=event_id)
    booked = await book_commerce_event(
        db,
        company=context.company,
        connection=conn,
        event_row=ev,
        user=user,
        overrides=_to_overrides(payload),
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        auto_booked=False,
    )
    return _booked_response(context.company.id, booked)


@router.post(
    "/companies/{company_id}/koblinger/hendelser/bokfor-alle",
    response_model=BulkBookEventsResponse,
    openapi_extra=key_post("bokføre alle klare synkroniserte oppgjør"),
)
async def book_all_ready_synced_events(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: BookAllEventsRequest | None = None,
) -> BulkBookEventsResponse:
    """Bulk-book all clean, unambiguous ``pending`` synced events into journal ``BILAG``.

    Automatically skips events marked ``needs_review`` (ambiguous VAT, foreign
    currency, or locked periods) so nothing uncertain is ever booked blindly.

    Requires ``ledger:write``. Needs ``post`` scope for agent keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    outcome = await koblinger_service.book_all_ready_events(
        db,
        company=context.company,
        user=user,
        connection_id=payload.connection_id if payload else None,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return bulk_book_response(context.company.id, outcome)


@router.post(
    "/companies/{company_id}/koblinger/hendelser/{event_id}/ignorer",
    response_model=CommerceEventSummaryResponse,
    openapi_extra=key_write("ignorere synkronisert oppgjør"),
)
async def ignore_synced_event(
    event_id: EventIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> CommerceEventSummaryResponse:
    """Mark an unbooked synced event as ignored (for example already imported via CSV).

    Refuses with 409 ``connector_event_already_booked`` if the event has already
    been booked (posted vouchers can only be corrected by reversal).

    Requires ``ledger:write``. Callable with a ``write`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    ev = await koblinger_service.ignore_event(db, company=context.company, event_id=event_id)
    return event_summary_response(ev, provider_name=_provider_label(ev.provider))


@router.post(
    "/companies/{company_id}/koblinger/hendelser/{event_id}/gjenopprett",
    response_model=CommerceEventSummaryResponse,
    openapi_extra=key_write("gjenopprette ignorert oppgjør"),
)
async def restore_synced_event(
    event_id: EventIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> CommerceEventSummaryResponse:
    """Restore an ignored synced event back into the pending review queue.

    Requires ``ledger:write``. Callable with a ``write`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    ev = await koblinger_service.restore_event(db, company=context.company, event_id=event_id)
    return event_summary_response(ev, provider_name=_provider_label(ev.provider))
