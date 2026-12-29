"""Frister: the company's deadlines with Skatteetaten and Brønnøysund, and iCal feed.

``GET    /companies/{id}/frister``
    Every deadline in the coming year, and the ones known to be missed in the
    year behind. Read-only, and stores nothing: the list is computed from the
    filings, the register answer and the company's settings each time.
``GET    /companies/{id}/frister/kalender``
    Whether the company has an active revocable iCal (.ics) feed (never returns
    the raw secret token).
``POST   /companies/{id}/frister/kalender``
    Create or rotate the company's revocable iCal feed and return the full feed
    URL once.
``DELETE /companies/{id}/frister/kalender``
    Disable the company's iCal feed immediately.
``GET    /frister/kalender/{token}.ics``
    Public, read-only RFC 5545 iCalendar subscription feed identified solely by
    the secret token. Contains statutory deadline dates and reminders only.

How the list is made, and why a deadline Myntos cannot see the answer to is
«not known» rather than missed, is in :mod:`myntos.domain.frister`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession
from myntos.api.files import file_response
from myntos.auth import rate_limit
from myntos.core.clock import oslo_today as _today
from myntos.core.config import get_settings
from myntos.core.error_messages_en import localize_text
from myntos.core.formatting import filename_orgnr
from myntos.domain.frister import calendar_feed, service
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["frister"])


def _feed_url(request: Request, raw_token: str) -> str:
    from myntos.core import brand

    settings = get_settings()
    base = (
        brand.public_api_url(settings)
        if settings.environment == "production"
        else str(request.base_url).rstrip("/")
    )
    return f"{base}/api/v1/frister/kalender/{raw_token}.ics"


class FristResponse(BaseModel):
    kind: str
    label: str
    deadline: date
    year: int
    recipient: str
    files_from_myntos: bool
    done: bool | None
    done_by: str | None
    is_overdue: bool
    note: str | None
    termin: int | None
    naering: str | None
    kilde: str
    opprinnelig_frist: date | None
    flyttet_grunn: str | None = None


class UnmarkedZeroMvaTermResponse(BaseModel):
    """Past-deadline 0 kr VAT term inside the books not yet filed or marked as sent."""

    year: int
    termin: int
    label: str
    deadline: date
    naering: str | None = None


class FristerResponse(BaseModel):
    company_id: int
    today: date
    until: date
    organisation_form: str | None
    covers_yearly: bool
    vat_registered: bool
    register_checked_at: datetime | None
    wound_up_on: date | None
    skatteetaten_status: str
    skatteetaten_melding: str | None
    skatteetaten_systembruker_klar: bool
    frister: list[FristResponse]
    unmarked_zero_mva_terms: list[UnmarkedZeroMvaTermResponse] = Field(default_factory=list)
    skatteetaten_mangler: list[str] = Field(default_factory=list)


@router.get("/companies/{company_id}/frister", openapi_extra=KEY_READ)
async def frister(
    context: CurrentCompany,
    db: DbSession,
    fra_skatteetaten: Annotated[bool, Query()] = False,
) -> FristerResponse:
    """The company's deadlines with the authorities for the coming year, and which are met.

    A Norwegian company owes the state a handful of reports and payments on
    fixed dates, and missing one costs a fee (gebyr) or an extra tax
    (tilleggsskatt). This lists them for one company, soonest first, from
    ``today`` (in Norway) to ``until``, a year later. Behind ``today`` it lists
    only what is known to be missed, for at most a year.

    By default (``fra_skatteetaten=false``), Myntos computes every date locally
    from Norwegian law and the company's settings without making any external
    network call. Pass ``?fra_skatteetaten=true`` to also query Skatteetaten's
    Frister API (``skatteetaten:frister``) through the company's approved Altinn
    3 systembruker (``ske-frister``). A row Skatteetaten lists with the same date
    gets ``kilde="skatteetaten"``, and a later date from Skatteetaten (an
    extension, utsatt frist) wins over the computed one, which is kept in
    ``opprinnelig_frist``. A deadline that fits no computed row is added with
    Skatteetaten's own title as ``label``, usually as
    ``kind="annen_skattefrist"``, and with ``done=null``: Skatteetaten does not
    say whether a duty is met, also not for the deadlines that have passed. If
    the deployment is unconfigured, the
    company lacks an approved systembruker, or Skatteetaten refuses or cannot
    be reached, the route falls back cleanly to computed dates and explains why
    in ``skatteetaten_status`` and ``skatteetaten_melding``.

    Each row of ``frister``:

    - ``kind``: what is due. ``mva_melding`` (the VAT return for one period,
      «termin»), ``a_melding`` (monthly payroll & employment report, shown
      only for companies with at least one active employee or posted payroll
      run), ``sammenstillingsoppgave`` (annual employee income summary due 1
      February, shown only for companies with employees/payroll),
      ``skattemelding`` (the yearly tax return), ``arsregnskap`` (the annual
      accounts, to Brønnøysund's Regnskapsregisteret),
      ``aksjonaerregisteroppgave`` (the yearly report of who owns the shares),
      ``forskuddsskatt`` (a payment of advance tax), or ``annen_skattefrist``
      (an additional company-specific deadline reported by Skatteetaten's
      Frister API).
    - ``label``: how a person reads it, in Norwegian. ``deadline``: the last
      day. Statutory Skatteetaten deadlines falling on a weekend or an official
      Norwegian public holiday (bevegelige og faste helligdager, lov om
      helligdager og helligdagsfred) are automatically moved to the next
      Norwegian business day (skatteforvaltningsloven § 5-5 / domstolloven
      § 149); ``arsregnskap`` to Regnskapsregisteret stays fixed on 31 July.
    - ``kilde``: ``"beregnet"`` (computed from Norwegian law) or
      ``"skatteetaten"`` (confirmed or supplied by Skatteetaten's Frister API).
      ``opprinnelig_frist`` holds the original statutory date whenever the
      deadline shifted off a weekend/holiday (with ``flyttet_grunn`` naming the
      weekend day or public holiday, e.g. ``"søndag"`` or ``"Langfredag"``) or
      when Skatteetaten moved/extended the deadline (``flyttet_grunn=null``).
    - ``year``: the year the duty is about (the income year, or the VAT /
      A-melding period's year), not the year the date falls in. ``termin`` is
      the VAT period's number (or month 1-12 for ``a_melding``); and for a
      company that files two VAT returns, ``naering`` names which
      (``alminnelig`` or ``primaernaering``).
    - ``recipient``: ``skatteetaten``, ``bronnoysund``, or ``ansatte``.
    - ``files_from_myntos``: whether it can be filed or produced from Myntos
      today: the VAT return (``/mva``), A-melding and Sammenstillingsoppgave
      (``/amelding``), skattemelding for AS and ENK (``/skattemelding``),
      aksjonærregisteroppgaven (``/aksjonaer``) and årsregnskap
      (``/aarsregnskap``). Everything else is done somewhere else; ``note``
      says what to know.
    - ``done``: ``true`` when Myntos knows it is met, and ``done_by`` says who
      says so: ``myntos`` (filed from Myntos, including a sent A-melding
      awaiting A03 feedback from Skatteetaten, which carries a note and never
      shows as overdue), ``annet_program`` (the person
      recorded that another program filed the VAT period or A-melding month),
      ``regnskapsregisteret`` (Brønnøysund lists the accounts as received), or
      ``skatteetaten`` (a fetched A07 report from Skatteetaten holds the month's
      A-melding).
      ``false`` when Myntos knows it is not: a VAT period inside the books with
      nothing filed (and, for past-deadline VAT periods, no later VAT return
      already delivered for the same melding), an upcoming A-melding month
      inside the books or a past-deadline A-melding month with a posted Myntos
      payroll run and no later delivered month, or accounts Brønnøysund had not
      received when it was last asked after the deadline.
      ``null`` when Myntos cannot know, which is most of them: a payment, or
      something filed from another program. Never treat ``null`` as missed.
    - ``is_overdue``: ``done`` is false and the deadline has passed.

    ``skatteetaten_systembruker_klar`` is true when this deployment has Frister
    configured and the company has an approved Altinn 3 systembruker covering
    ``ske-frister``. ``skatteetaten_status`` is ``ikke_hentet``, ``hentet``,
    ``delvis_hentet``, ``ikke_konfigurert``, ``mangler_systembruker``, or
    ``utilgjengelig``. With ``delvis_hentet`` Skatteetaten answered, but not with
    everything: ``skatteetaten_mangler`` names what is missing (``skatt``,
    ``merverdiavgift``, ``forfalte`` for the deadlines that have passed, or
    ``ukjent``), and those dates are the computed ones. Do not conclude that a
    deadline missing there does not exist.

    ``covers_yearly`` false means the company's ``organisation_form`` is one
    whose yearly deadlines Myntos does not list yet (only AS, ASA and ENK
    are), so the list has the VAT periods and nothing else. ``vat_registered``
    false means there are no VAT periods. ``register_checked_at`` is when
    Brønnøysund was last asked, which is how fresh an ``arsregnskap`` answer
    is. ``wound_up_on`` set means the books end on that day: the last year's
    skattemelding goes before the company is deleted, on no fixed date, so it
    is not in the list.

    ``a_melding`` and ``sammenstillingsoppgave`` are omitted for companies with
    neither active employees nor posted payroll runs in Myntos.

    ``unmarked_zero_mva_terms`` lists past-deadline empty (0 kr) VAT periods
    inside the company's VAT-registered books (within the past year, not
    preceding a later delivered return) that have neither been filed nor marked
    as sent from another program. They are kept out of ``frister`` so historical
    empty terms do not spam individual overdue rows, yet exposed here so
    required zero-krone VAT returns (nullmelding) are never forgotten silently.
    Needs ``ledger:read``, which every role has; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    today = _today()
    found = await service.for_company(
        db,
        company,
        today,
        hent_fra_skatteetaten=fra_skatteetaten and not getattr(company, "is_test", False),
    )
    return FristerResponse(
        company_id=company.id,
        today=found.today,
        until=found.until,
        organisation_form=company.organisation_form,
        covers_yearly=found.covers_yearly,
        vat_registered=company.vat_registered,
        register_checked_at=found.register_checked_at,
        wound_up_on=found.wound_up_on,
        skatteetaten_status=found.skatteetaten_status,
        skatteetaten_melding=(
            localize_text(found.skatteetaten_melding) if found.skatteetaten_melding else None
        ),
        skatteetaten_mangler=list(found.skatteetaten_mangler),
        skatteetaten_systembruker_klar=found.skatteetaten_systembruker_klar,
        frister=[
            FristResponse(
                kind=frist.kind.value,
                label=frist.label,
                deadline=frist.deadline,
                year=frist.year,
                recipient=frist.recipient.value,
                files_from_myntos=frist.files_from_myntos,
                done=frist.done,
                done_by=frist.done_by,
                is_overdue=frist.is_overdue(today),
                note=frist.note,
                termin=frist.termin,
                naering=frist.naering,
                kilde=frist.kilde,
                opprinnelig_frist=frist.opprinnelig_frist,
                flyttet_grunn=frist.flyttet_grunn,
            )
            for frist in found.frister
        ],
        unmarked_zero_mva_terms=[
            UnmarkedZeroMvaTermResponse(
                year=term.year,
                termin=term.termin,
                label=term.label,
                deadline=term.deadline,
                naering=term.naering,
            )
            for term in found.unmarked_zero_mva_terms
        ],
    )


class CalendarFeedStatusResponse(BaseModel):
    company_id: int
    active: bool
    created_at: datetime | None
    rotated_at: datetime | None


class CalendarFeedCreatedResponse(CalendarFeedStatusResponse):
    #: Full subscription URL carrying the secret token. Returned once on create
    #: or rotate and never stored in plaintext.
    feed_url: str


@router.get("/companies/{company_id}/frister/kalender", openapi_extra=KEY_READ)
async def get_calendar_feed_status(
    context: CurrentCompany, db: DbSession
) -> CalendarFeedStatusResponse:
    """Whether this company has an active iCal (.ics) deadline subscription feed.

    Returns ``active``, ``created_at``, and ``rotated_at``, and never returns
    the secret subscription URL or token. Needs ``ledger:read`` (every company
    role); agent keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    info = await calendar_feed.get_status(db, context.company)
    return CalendarFeedStatusResponse(
        company_id=context.company.id,
        active=info.active,
        created_at=info.created_at,
        rotated_at=info.rotated_at,
    )


@router.post("/companies/{company_id}/frister/kalender")
async def create_or_rotate_calendar_feed(
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CalendarFeedCreatedResponse:
    """Create or rotate the company's revocable iCal (.ics) deadline subscription link.

    Generates a fresh 256-bit secret token, stores only its SHA-256 hash, and
    returns the full ``feed_url`` once. If a feed was already active, the old
    URL stops working immediately.

    Needs ``organization:manage`` (owner or administrator). Closed to agent keys
    so an unauthenticated secret subscription URL is never pasted into chat logs.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    issued = await calendar_feed.create_or_rotate(db, context.company, user_id=user.id)
    return CalendarFeedCreatedResponse(
        company_id=context.company.id,
        active=issued.status.active,
        created_at=issued.status.created_at,
        rotated_at=issued.status.rotated_at,
        feed_url=_feed_url(request, issued.raw_token),
    )


@router.delete(
    "/companies/{company_id}/frister/kalender",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_calendar_feed(context: CurrentCompany, db: DbSession) -> Response:
    """Disable and revoke the company's iCal (.ics) deadline subscription link.

    Immediately invalidates any subscribed calendar URL so subsequent fetches
    return HTTP 404. Needs ``organization:manage`` (owner or administrator).
    Closed to agent keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await calendar_feed.revoke(db, context.company)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/frister/kalender/{token}.ics",
    dependencies=[Depends(rate_limit.check_public_token_rate_limit)],
)
async def public_calendar_feed(token: str, db: DbSession) -> Response:
    """Public read-only RFC 5545 iCal (.ics) subscription feed for one company's deadlines.

    Authenticated solely by the opaque secret ``token`` in the URL so Apple
    Calendar, Google Calendar and Outlook can poll it without cookies. Returns
    statutory deadline dates, recipient names, company name and 7-day / 1-day
    ``VALARM`` reminders, with zero accounting figures or sensitive book data.
    Returns HTTP 404 when the token is unknown, rotated, revoked or belongs to
    a closed company.
    """
    company = await calendar_feed.resolve_company(db, token)
    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="kalenderlenken er ugyldig eller deaktivert",
        )
    today = _today()
    found = await service.for_company(db, company, today)
    ics = calendar_feed.render_ics(company, found)
    slug = filename_orgnr(company.orgnr, company_id=company.id)
    return file_response(
        ics.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        filename=f"frister-{slug}.ics",
        disposition="inline",
        fallback="frister.ics",
        extra_headers={"Cache-Control": "private, no-store"},
    )
