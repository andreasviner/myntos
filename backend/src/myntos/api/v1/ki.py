"""KI plans, monthly subscriptions, invoices, file reading, and KI chat.

The books are free and stay free. What a KI plan buys is the two larger levels
of Løynd («Medium» and «Smart») with weekly quotas that reset every Monday at
00:00 Norwegian time; «Lite» stays unlimited for every company with KI turned
on. Internally each plan carries a weekly value budget in NOK (ex. VAT) spent
at Løynd's live ``/v1/models`` prices, and every user-facing surface and API
response reports remaining quota purely in percent (0 to 100 %).

Plans are billed monthly by Norwegian section 5-1 invoice (sent as EHF over
Peppol when the company can receive EHF, and as PDF by email and downloadable
in Myntos). Legacy one-off Mollie checkout routes stay intact for backwards
compatibility.

Reading plans, KI status, KI invoices, and saved chat threads is ``KEY_READ``.
Sending chat messages and creating/deleting threads are ``key_write`` routes.
Changing or canceling a subscription (and starting a payment) is owner-only
(``billing:manage``) and never open to agent keys (docs/agents-and-api.md rule 5).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, File, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.i18n import current_language
from myntos.core.urls import safe_https_url
from myntos.domain.analyse.charts import Chart
from myntos.domain.bilag import derived
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import READ_AS
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ki import chat as ki_chat
from myntos.domain.ki import chat_actions, chat_charts, chat_context
from myntos.domain.ki import invoicing as ki_invoicing
from myntos.domain.ki import plans as ki_plans
from myntos.domain.ki import router as ki_router
from myntos.domain.ki import service as ki_service
from myntos.domain.ki.errors import (
    KiBillingNotConfiguredError,
    KiModelUnavailableError,
    KiPaymentNotFoundError,
    KiPaymentProviderError,
    KiPlanNotFoundError,
    KiPurchaseNotAvailableError,
    KiTermsAcceptanceRequiredError,
    KiTurnedOffError,
)
from myntos.domain.ki.models import (
    KiBillingInvoice,
    KiChatMessage,
    KiChatThread,
    KiPeriod,
    KiPeriodStatus,
    KiSubscription,
    KiSubscriptionStatus,
)
from myntos.domain.ki_questions import service as ki_question_log
from myntos.domain.ki_questions.models import KiQuestionSurface
from myntos.domain.ledger import parties as party_service
from myntos.domain.peppol.errors import CompanyNotConfirmedError
from myntos.integrations import loynd, mollie, vertex

logger = logging.getLogger(__name__)

_CHAT_MAX_TOKENS = 1800
_SSE_START = "start"
_SSE_STATUS = "status"
_SSE_THINKING = "tenker"
_SSE_DELTA = "delta"
_SSE_CHART = "diagram"
_SSE_ACTION = "forslag"
_SSE_DONE = "ferdig"
_SSE_ERROR = "feil"


@dataclass
class KiQuestionMeta:
    """User-prompt metadata attached to a :class:`KiRequest` for anonymous logging.

    Every interactive AI surface passes this once to :func:`ki_request` so
    :meth:`KiRequest.finish` is the single place that scrubs PII and writes to
    ``ki_question_log`` alongside weekly quota accounting.
    """

    surface: KiQuestionSurface
    text: str | None = None
    outcome: str | None = None
    route_href: str | None = None
    company_name: str | None = None
    user_name: str | None = None
    party_names: Sequence[str] = ()
    language: str | None = None


@dataclass
class KiRequest:
    """The model one request asks, at the level the company's plan allows.

    Built by :func:`ki_request` before the first question and finished by
    :meth:`finish` after the last, by every route with a level beside its text
    box (the bilag on ``/kontantstrom/``, both boxes on ``/faktura/``, frontpage
    routing, KI chat on ``/ki/``, help drawer, and employee portals), so the rule
    for which level a question gets, quota counting, and anonymous PII-redacted
    question logging all live in one place.
    """

    model: loynd.Model
    resolution: ki_service.Resolution
    question: KiQuestionMeta | None = None
    cost_nok: Decimal = Decimal("0.000000")
    finished: bool = False

    @property
    def level(self) -> loynd.Level:
        """The level that answered: lower than asked when it fell back."""
        return self.model.level

    async def finish(
        self,
        db: AsyncSession,
        *,
        outcome: str | None = None,
        route_href: str | None = None,
        party_names: Sequence[str] | None = None,
        ki_used: bool = True,
    ) -> list[str]:
        """Count paid NOK spend, log anonymous redacted question if attached, and return notices."""
        notices = [self.resolution.notice] if self.resolution.notice else []
        if self.model.custom_fell_back:
            notices.append(ki_service.CUSTOM_REFUSED)
        elif self.model.fell_back:
            notices.append(ki_service.REFUSED)
        if self.finished:
            return notices
        self.finished = True
        cost = await self.model.cost_nok()
        self.cost_nok = cost
        await ki_service.record_usage(
            db,
            self.resolution.period_id,
            cost,
            tokens=self.model.usage.total,
            company_id=self.resolution.company_id,
            week_start=self.resolution.week_start,
        )
        if self.question is not None and self.question.text and self.question.text.strip():
            await ki_question_log.record(
                db,
                surface=self.question.surface,
                text=self.question.text,
                outcome=outcome or self.question.outcome,
                route_href=route_href or self.question.route_href,
                ki_level=self.level.value if ki_used else None,
                ki_used=ki_used,
                language=self.question.language or current_language(),
                company_name=self.question.company_name,
                user_name=self.question.user_name,
                party_names=party_names if party_names is not None else self.question.party_names,
            )
        return notices

    async def finish_best_effort(self, request: Request) -> None:
        """Record any already-incurred paid usage if a stream aborted before ``finish()``."""
        if self.finished:
            return
        cost = await self.model.cost_nok()
        tokens = self.model.usage.total
        if cost <= 0 and tokens <= 0:
            return
        self.finished = True
        self.cost_nok = cost
        from myntos.api.v1.saft_innlesing import get_import_sessions

        provider = request.app.dependency_overrides.get(get_import_sessions, get_import_sessions)
        sessions = provider()
        try:
            async with sessions() as bg_db:
                await ki_service.record_usage(
                    bg_db,
                    self.resolution.period_id,
                    cost,
                    tokens=tokens,
                    company_id=self.resolution.company_id,
                    week_start=self.resolution.week_start,
                )
                await bg_db.commit()
        except Exception:
            logger.warning("Could not persist partial KI stream usage", exc_info=True)


_PAID_STREAM_CONCURRENCY = 3
_paid_stream_semaphores: dict[int, asyncio.Semaphore] = {}


def paid_stream_gate(company_id: int) -> asyncio.Semaphore:
    """Per-company semaphore capping concurrent paid interactive KI streams."""
    sem = _paid_stream_semaphores.get(company_id)
    if sem is None:
        if len(_paid_stream_semaphores) > 2048:
            # Evict only idle semaphores (all slots unheld) so active streams
            # never lose their concurrency gate mid-request.
            idle = [
                cid
                for cid, s in _paid_stream_semaphores.items()
                if getattr(s, "_value", 0) >= _PAID_STREAM_CONCURRENCY
            ]
            for cid in idle:
                _paid_stream_semaphores.pop(cid, None)
        sem = _paid_stream_semaphores[company_id] = asyncio.Semaphore(_PAID_STREAM_CONCURRENCY)
    return sem


async def ki_request(
    db: AsyncSession,
    company_id: int,
    wanted: loynd.Level,
    *,
    question: KiQuestionMeta | None = None,
) -> KiRequest:
    resolution = await ki_service.resolve(db, company_id, wanted)
    return KiRequest(
        model=loynd.Model(
            resolution.level,
            custom=resolution.custom_target,
            custom_free=resolution.custom_free_target,
        ),
        resolution=resolution,
        question=question,
    )


router = APIRouter(tags=["ki"])


# --- Plans & status -----------------------------------------------------------------


class PlanResponse(BaseModel):
    code: str = Field(
        description=(
            "Stable name of the plan, sent back to choose it: `start`, `pluss`, `pro`, `ekspert`."
        )
    )
    name: str = Field(description="The plan's name as the page shows it, in Norwegian.")
    price_excl_vat: Decimal = Field(description="Kroner per month, excluding 25 % VAT.")
    vat: Decimal = Field(description="The VAT on one month, in kroner.")
    price_incl_vat: Decimal = Field(description="What one month costs with VAT, in kroner.")
    quota_label: str = Field(
        description=(
            "Relative weekly quota tier label as printed on the plan card, in Norwegian "
            "(for example «Standard ukekvote», «5× ukekvote», «15× ukekvote», «80× ukekvote»). "  # noqa: RUF001
            "Paid usage is tracked internally from live model and integration costs and shown "
            "as remaining percent."
        )
    )
    summary: str = Field(description="One line about who the plan suits, in Norwegian.")
    includes_ultra: bool = Field(
        description="Whether this plan grants access to the «Ultra» level (Vertex AI EU)."
    )
    ehf_monthly_limit: int | None = Field(
        default=None,
        description=(
            "Monthly Peppol EHF fair-use cap (sent and received EHF documents combined) "
            "while this plan is active, or null if uncapped."
        ),
    )


def _plan(plan: ki_plans.Plan) -> PlanResponse:
    return PlanResponse(
        code=plan.code,
        name=plan.name,
        price_excl_vat=plan.price_excl_vat,
        vat=plan.vat,
        price_incl_vat=plan.price_incl_vat,
        quota_label=plan.quota_label,
        summary=plan.summary,
        includes_ultra=plan.includes_ultra,
        ehf_monthly_limit=ki_plans.effective_ehf_monthly_limit(plan.code),
    )


class PlansResponse(BaseModel):
    plans: list[PlanResponse]
    currency: str = Field(description="Always `NOK`.")
    levels: list[str] = Field(
        description=(
            "The levels a KI request can ask for, cheapest first: `free` (unlimited for every "
            "company with KI on), `medium` and `thinking` (any active KI plan with weekly quota "
            "remaining), and `ultra` (frontier Gemini model on Vertex AI in the EU, available on "
            "`pro` and `ekspert` plans when Vertex AI EU is configured)."
        )
    )


@router.get("/ki/planer", openapi_extra=KEY_READ)
async def list_plans(user: CurrentUser) -> PlansResponse:
    """The KI plans available, their relative weekly quota tiers, and the KI levels.

    Paid plans give weekly quotas on «Medium» and «Smart» (plus «Ultra» on
    «KI Pro» and «KI Ekspert»), resetting every Monday at 00:00 Norwegian time
    and reported as remaining percent, billed monthly by invoice. «Lite» is
    unlimited for every company with KI enabled. Prices are in NOK; 25 % VAT
    applies on top.
    """
    del user
    return PlansResponse(
        plans=[_plan(plan) for plan in ki_plans.PLANS],
        currency=ki_plans.CURRENCY,
        levels=[level.value for level in loynd.Level],
    )


class PeriodResponse(BaseModel):
    reference: str = Field(description="Myntos's reference for the one-off purchase.")
    plan: str = Field(description="The plan's code, as in `GET /api/v1/ki/planer`.")
    plan_name: str
    status: KiPeriodStatus = Field(
        description=(
            "`open` (checkout started, not finished), `paid`, or how it ended without "
            "payment: `failed`, `canceled`, `expired`."
        )
    )
    remaining_percent: int = Field(
        ge=0,
        le=100,
        description="Percentage of this month's paid KI quota remaining (0 to 100).",
    )
    used_percent: int = Field(
        ge=0,
        le=100,
        description="Percentage of this month's paid KI quota used (100 minus remaining_percent).",
    )
    amount: Decimal = Field(description="What was charged, including VAT, in kroner.")
    starts_at: datetime | None = Field(description="Set once paid.")
    ends_at: datetime | None = Field(
        description="Set once paid. One calendar month after the start."
    )
    test: bool = Field(description="Paid with Mollie's test mode: no money moved.")


def _period(period: KiPeriod) -> PeriodResponse:
    plan = ki_plans.by_code(period.plan)
    rem = ki_service.period_remaining_percent(period)
    return PeriodResponse(
        reference=period.reference,
        plan=period.plan,
        plan_name=plan.name if plan else period.plan,
        status=KiPeriodStatus(period.status),
        remaining_percent=rem,
        used_percent=100 - rem,
        amount=period.amount,
        starts_at=as_utc(period.starts_at) if period.starts_at else None,
        ends_at=as_utc(period.ends_at) if period.ends_at else None,
        test=period.mollie_mode != "live",
    )


class SubscriptionResponse(BaseModel):
    plan: str = Field(description="Active plan code: `start`, `pluss`, or `pro`.")
    plan_name: str
    status: KiSubscriptionStatus = Field(
        description="`active` (renews monthly), `canceling` (runs until period end), or `canceled`."
    )
    quota_label: str = Field(
        description="Relative weekly quota tier label for this plan, in Norwegian."
    )
    price_excl_vat: Decimal
    vat_amount: Decimal
    price_incl_vat: Decimal
    billed_excl_vat: Decimal = Field(
        description=(
            "Total amount (excl. VAT) already invoiced in this running billing period. "
            "Used to compute the exact mid-period upgrade difference."
        )
    )
    currency: str
    billing_email: str | None
    started_at: datetime
    current_period_start: datetime
    current_period_end: datetime
    cancel_at_period_end: bool
    canceled_at: datetime | None
    terms_accepted_at: datetime | None = Field(
        default=None,
        description="When an owner last confirmed the KI plan agreement and terms.",
    )
    terms_version: str | None = Field(
        default=None,
        description="Published version date of `/vilkar/#ki-planer` accepted at activation/change.",
    )


def _subscription(
    sub: KiSubscription, *, billed_excl_vat: Decimal = Decimal("0.00")
) -> SubscriptionResponse:
    plan = ki_plans.by_code(sub.plan)
    return SubscriptionResponse(
        plan=sub.plan,
        plan_name=plan.name if plan else sub.plan,
        status=KiSubscriptionStatus(sub.status),
        quota_label=plan.quota_label if plan else sub.plan,
        price_excl_vat=sub.price_excl_vat,
        vat_amount=sub.vat_amount,
        price_incl_vat=sub.price_incl_vat,
        billed_excl_vat=billed_excl_vat,
        currency=sub.currency,
        billing_email=sub.billing_email,
        started_at=as_utc(sub.started_at),
        current_period_start=as_utc(sub.current_period_start),
        current_period_end=as_utc(sub.current_period_end),
        cancel_at_period_end=sub.cancel_at_period_end,
        canceled_at=as_utc(sub.canceled_at) if sub.canceled_at else None,
        terms_accepted_at=as_utc(sub.terms_accepted_at) if sub.terms_accepted_at else None,
        terms_version=sub.terms_version,
    )


class WeeklyUsageResponse(BaseModel):
    week_start: date = Field(description="Monday date (Europe/Oslo) of the current usage week.")
    resets_at: datetime = Field(
        description="UTC instant when next week's quota begins (Monday 00:00 Oslo)."
    )
    remaining_percent: int = Field(
        ge=0,
        le=100,
        description=(
            "Percentage of this week's paid KI quota remaining (0 to 100). "
            "0 means this week's quota is exhausted and «Lite» answers until Monday reset."
        ),
    )
    used_percent: int = Field(
        ge=0,
        le=100,
        description=(
            "Percentage of this week's paid KI quota used so far (100 minus remaining_percent)."
        ),
    )


def _weekly(quota: ki_service.WeeklyQuota) -> WeeklyUsageResponse:
    return WeeklyUsageResponse(
        week_start=quota.week_start,
        resets_at=as_utc(quota.resets_at),
        remaining_percent=quota.remaining_percent,
        used_percent=quota.used_percent,
    )


class KiInvoiceResponse(BaseModel):
    id: int
    plan: str
    plan_name: str
    period_start: date
    period_end: date
    invoice_number: str | None
    amount_excl_vat: Decimal
    vat_amount: Decimal
    amount_incl_vat: Decimal
    currency: str
    issued_on: date
    due_date: date
    delivery_method: str = Field(description="`ehf`, `email`, or `portal`.")
    delivery_status: str = Field(description="`pending`, `sent`, `delivered`, or `failed`.")
    delivered_at: datetime | None
    has_pdf: bool


def _invoice(row: KiBillingInvoice) -> KiInvoiceResponse:
    plan = ki_plans.by_code(row.plan)
    return KiInvoiceResponse(
        id=row.id,
        plan=row.plan,
        plan_name=plan.name if plan else row.plan,
        period_start=row.period_start,
        period_end=row.period_end,
        invoice_number=row.invoice_number,
        amount_excl_vat=row.amount_excl_vat,
        vat_amount=row.vat_amount,
        amount_incl_vat=row.amount_incl_vat,
        currency=row.currency,
        issued_on=row.issued_on,
        due_date=row.due_date,
        delivery_method=row.delivery_method,
        delivery_status=row.delivery_status,
        delivered_at=as_utc(row.delivered_at) if row.delivered_at else None,
        has_pdf=row.seller_document_id is not None,
    )


class LevelResponse(BaseModel):
    level: loynd.Level
    name: str = Field(description="As the page shows it: «Lite», «Medium», «Smart», «Ultra».")
    available: bool = Field(
        description=(
            "Whether a request asking for this level gets it now. A request asking for one that "
            "is not available is still answered, at `free`, with a warning saying why."
        )
    )


class CustomBackendSummaryResponse(BaseModel):
    enabled: bool = Field(description="Always true when present.")
    provider: str = Field(description="Preset type: `loynd` or `custom`.")
    levels: list[loynd.Level] = Field(
        description="KI levels currently routed to the company's own AI backend."
    )


class KiStatusResponse(BaseModel):
    ki_enabled: bool = Field(
        description="The company's own switch. Off means no model sees anything, at any level."
    )
    model_available: bool = Field(
        description=(
            "Whether a model is available for this company (either built-in Løynd or an active "
            "custom AI backend)."
        )
    )
    plans_on_sale: bool = Field(
        description=(
            "Whether this deployment offers KI plans (either monthly invoiced subscriptions or "
            "one-off Mollie checkout)."
        )
    )
    can_buy: bool = Field(
        description=(
            "Whether this deployment offers plans and the caller may activate or buy one for this "
            "company (only the company's owners can). Never open to an agent key."
        )
    )
    subscription_available: bool = Field(
        description="Whether monthly invoiced KI subscriptions are configured on this deployment."
    )
    can_manage_subscription: bool = Field(
        description="Whether the caller may activate, change, or cancel a monthly KI subscription."
    )
    is_billing_company: bool = Field(
        default=False,
        description=(
            "Whether this company is the deployment's own billing company "
            "(`KI_BILLING_COMPANY_ID`). The billing company never invoices itself "
            "or sends itself an EHF."
        ),
    )
    terms_version: str = Field(
        default=ki_plans.CURRENT_TERMS_VERSION,
        description="Current published version date of `/vilkar/#ki-planer`.",
    )
    levels: list[LevelResponse]
    subscription: SubscriptionResponse | None = Field(
        description="The active or canceling monthly KI subscription, if one is running."
    )
    weekly: WeeklyUsageResponse | None = Field(
        description="This week's paid KI quota remaining in percent, when a plan is active."
    )
    current: PeriodResponse | None = Field(
        description="The one-off Mollie month running now, if one is."
    )
    upcoming: list[PeriodResponse] = Field(
        description="One-off months already paid for that start when the current one ends."
    )
    custom_backend: CustomBackendSummaryResponse | None = Field(
        default=None,
        description=(
            "Summary of the company's own custom AI backend when enabled (provider and covered "
            "levels), or null when using Myntos's built-in KI."
        ),
    )


@router.get("/companies/{company_id}/ki", openapi_extra=KEY_READ)
async def ki_status(context: CurrentCompany, db: DbSession) -> KiStatusResponse:
    """The company's KI status: switch, levels, plan, weekly quota, and custom backend summary.

    Read this before asking for `medium` or `thinking` on any KI route, or read
    the `ki_level` the answer comes back with: a paid level without an active
    plan (and without a custom AI backend covering that level) or after the
    weekly quota is spent answers at `free` with a notice, never an error.
    Requires ``ledger:read``; employee portal users call
    ``GET /api/v1/companies/{company_id}/ansatt/ki/status`` instead so billing
    emails, subscription pricing, and custom backend details stay inside books.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    builtin_ready = loynd.is_configured()
    custom_summary = await ki_backend.summary_for_company(db, company.id)
    custom_levels = set(custom_summary.levels) if custom_summary is not None else set()
    model_ready = builtin_ready or bool(custom_levels)
    model = company.ki_enabled and model_ready
    sub = await ki_service.active_subscription(db, company.id)
    current = await ki_service.current(db, company.id)
    quota = await ki_service.weekly_quota(db, company.id, subscription=sub, period=current)
    has_period_value = current is not None and ki_service.has_period_quota(current)
    paid_ok = (
        company.ki_enabled
        and builtin_ready
        and quota is not None
        and not quota.exhausted
        and (sub is not None or has_period_value)
    )
    active_plan_code = (
        sub.plan if sub is not None else (current.plan if current is not None else None)
    )
    ultra_ok = (
        paid_ok
        and vertex.is_configured()
        and ki_service.plan_allows_level(active_plan_code, loynd.Level.ULTRA)
    )
    sub_available = ki_invoicing.is_billing_configured() and builtin_ready
    mollie_available = mollie.is_configured() and builtin_ready
    on_sale = sub_available or mollie_available
    is_owner = has_permission(context.membership.role, Permission.BILLING_MANAGE)
    billed_excl_vat = (
        await ki_invoicing.billed_excl_vat_for_period(db, company_id=company.id, subscription=sub)
        if sub is not None
        else Decimal("0.00")
    )

    def _level_available(level: loynd.Level) -> bool:
        if not model:
            return False
        if level in custom_levels:
            return True
        if level is loynd.Level.ULTRA:
            return ultra_ok
        if level.is_paid:
            return paid_ok
        return builtin_ready

    return KiStatusResponse(
        ki_enabled=company.ki_enabled,
        model_available=model_ready,
        plans_on_sale=on_sale,
        can_buy=on_sale and is_owner,
        subscription_available=sub_available,
        can_manage_subscription=sub_available and is_owner,
        is_billing_company=ki_invoicing.is_billing_company(company.id),
        terms_version=ki_plans.CURRENT_TERMS_VERSION,
        levels=[
            LevelResponse(
                level=level,
                name=ki_service.level_name(level),
                available=_level_available(level),
            )
            for level in loynd.Level
        ],
        subscription=_subscription(sub, billed_excl_vat=billed_excl_vat) if sub else None,
        weekly=_weekly(quota) if quota else None,
        current=_period(current) if current else None,
        upcoming=[_period(period) for period in await ki_service.upcoming(db, company.id)],
        custom_backend=(
            CustomBackendSummaryResponse(
                enabled=custom_summary.enabled,
                provider=custom_summary.provider,
                levels=list(custom_summary.levels),
            )
            if custom_summary is not None
            else None
        ),
    )


# --- Monthly subscriptions & invoicing ----------------------------------------------


class SubscriptionRequest(BaseModel):
    plan: str = Field(
        description="Plan code from `GET /api/v1/ki/planer`: `start`, `pluss`, `pro`, or `ekspert`."
    )
    billing_email: EmailStr | None = Field(
        default=None,
        description=(
            "Optional email address for PDF copies of monthly KI invoices. "
            "Defaults to the activating owner's account email."
        ),
    )
    terms_accepted: bool = Field(
        default=False,
        description=(
            "Must be `true`: confirms that the owner has authority to bind the company and "
            "accepts the KI plan terms (`/vilkar/#ki-planer`), pricing, and monthly invoicing."
        ),
    )


class SubscriptionActivationResponse(BaseModel):
    subscription: SubscriptionResponse
    invoice: KiInvoiceResponse | None = Field(
        description=(
            "The section 5-1 invoice issued for the new billing month or mid-period upgrade "
            "difference, or null when downgrading/reactivating inside an already-invoiced month "
            "(or when the company is the billing company)."
        )
    )
    weekly: WeeklyUsageResponse


@router.put("/companies/{company_id}/ki/abonnement")
async def set_subscription(
    payload: SubscriptionRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    mailer: OutgoingMail,
) -> SubscriptionActivationResponse:
    """Activate or switch the company's monthly invoiced KI subscription.

    Owner-only (``billing:manage``), never open to agent keys. Requires explicit
    confirmation of the agreement (``terms_accepted: true``) and records the
    acceptance timestamp and published terms version. Starting a new
    subscription immediately activates the chosen plan's weekly quota and
    issues the first month's Norwegian section 5-1 invoice from the configured
    billing company (delivered via EHF over Peppol when the company can receive
    EHF, plus PDF by email and downloadable in Myntos). Upgrading mid-month
    issues an immediate difference invoice for the remaining billing month;
    downgrading updates the weekly quota immediately with no extra invoice and
    applies the lower price from the next billing period.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    plan = ki_plans.by_code(payload.plan)
    if plan is None:
        raise KiPlanNotFoundError("ukjent KI-plan")
    if not loynd.is_configured() or not ki_invoicing.is_billing_configured():
        raise KiBillingNotConfiguredError(
            "Månedlig KI-abonnement kan ikke aktiveres i denne installasjonen."
        )
    if not context.company.ki_enabled:
        raise KiTurnedOffError("Slå på KI for selskapet før du velger en KI-plan.")
    if not context.company.is_verified:
        raise CompanyNotConfirmedError(
            "Bekreft selskapet med Altinn før du aktiverer et månedlig KI-abonnement."
        )
    if not payload.terms_accepted:
        raise KiTermsAcceptanceRequiredError(
            "Du må bekrefte at du har fullmakt til å binde selskapet og godta vilkårene "
            "for KI-planer."
        )

    billing_email = str(payload.billing_email) if payload.billing_email else user.email
    sub, change = await ki_service.activate_subscription(
        db,
        company_id=context.company.id,
        plan=plan,
        user_id=user.id,
        billing_email=billing_email,
        terms_accepted_at=utc_now(),
        terms_version=ki_plans.CURRENT_TERMS_VERSION,
    )

    invoice_row: KiBillingInvoice | None = None
    if change is ki_service.SubscriptionChange.NEW_PERIOD:
        invoice_row = await ki_invoicing.issue_subscription_invoice(
            db,
            storage,
            mailer,
            buyer=context.company,
            subscription=sub,
            deliver=False,
        )
    elif change is ki_service.SubscriptionChange.UPGRADE:
        invoice_row = await ki_invoicing.issue_upgrade_invoice(
            db,
            storage,
            mailer,
            buyer=context.company,
            subscription=sub,
            deliver=False,
        )

    if invoice_row is not None and invoice_row.delivery_status == "pending":
        # Commit the issued section 5-1 invoice BEFORE external EHF/email
        # delivery so a network failure cannot roll back an already-sent invoice.
        await db.commit()
        delivered = await ki_invoicing.deliver_billing_invoice(
            db, mailer=mailer, invoice_id=invoice_row.id
        )
        if delivered is not None:
            invoice_row = delivered

    billed_excl_vat = await ki_invoicing.billed_excl_vat_for_period(
        db, company_id=context.company.id, subscription=sub
    )
    quota = await ki_service.weekly_quota(db, context.company.id, subscription=sub)
    assert quota is not None  # noqa: S101 - subscription was just activated
    return SubscriptionActivationResponse(
        subscription=_subscription(sub, billed_excl_vat=billed_excl_vat),
        invoice=_invoice(invoice_row) if invoice_row is not None else None,
        weekly=_weekly(quota),
    )


@router.delete("/companies/{company_id}/ki/abonnement")
async def cancel_subscription(context: CurrentCompany, db: DbSession) -> SubscriptionResponse:
    """Cancel the company's monthly KI subscription at the end of the running month.

    Owner-only (``billing:manage``), never open to agent keys. Paid levels stay
    available with the plan's weekly quota until ``current_period_end``, and no
    further monthly invoice is issued after that.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    sub = await ki_service.cancel_subscription(db, company_id=context.company.id)
    billed_excl_vat = await ki_invoicing.billed_excl_vat_for_period(
        db, company_id=context.company.id, subscription=sub
    )
    return _subscription(sub, billed_excl_vat=billed_excl_vat)


@router.get("/companies/{company_id}/ki/fakturaer", openapi_extra=KEY_READ)
async def list_ki_invoices(context: CurrentCompany, db: DbSession) -> list[KiInvoiceResponse]:
    """List monthly invoices issued for this company's KI subscription, newest first.

    Each row gives the invoice number, billing period, amounts in NOK (excl. VAT,
    VAT, incl. VAT), due date, delivery method (`ehf`, `email`, or `portal`),
    and whether the PDF can be downloaded via ``GET …/ki/fakturaer/{invoice_id}/pdf``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await ki_invoicing.list_invoices(db, context.company.id)
    return [_invoice(row) for row in rows]


@router.get("/companies/{company_id}/ki/fakturaer/{invoice_id}/pdf", openapi_extra=KEY_READ)
async def download_ki_invoice_pdf(
    invoice_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Download the PDF of one monthly KI subscription invoice for this company.

    404 ``ki_invoice_not_found`` when the id does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await ki_invoicing.get_invoice_pdf(
        db, company_id=context.company.id, invoice_id=invoice_id
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=filename,
        disposition="attachment",
        fallback="ki-faktura.pdf",
    )


# --- Legacy one-off Mollie checkout -------------------------------------------------


class PurchaseRequest(BaseModel):
    plan: str = Field(description="The plan's code from `GET /api/v1/ki/planer`.")


class PurchaseResponse(BaseModel):
    reference: str
    checkout_url: str = Field(description="Mollie's payment page. Send the browser there.")


@router.post("/companies/{company_id}/ki/betaling", status_code=status.HTTP_201_CREATED)
async def start_purchase(
    payload: PurchaseRequest, context: CurrentCompany, db: DbSession
) -> PurchaseResponse:
    """Start paying for one month of a plan, and get Mollie's checkout page.

    Only the company's owners may buy (``billing:manage``), and never with an
    agent key. The month starts when the payment is confirmed, or when the month
    already paid for ends, whichever is later. Nothing is charged again later.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    plan = ki_plans.by_code(payload.plan)
    if plan is None:
        raise KiPlanNotFoundError("ukjent KI-plan")
    mode = mollie.active_mode()
    if mode is None or not loynd.is_configured():
        raise KiPurchaseNotAvailableError("KI-planer kan ikke kjøpes i denne installasjonen")
    if not context.company.ki_enabled:
        raise KiTurnedOffError("Slå på KI for selskapet før du kjøper en plan.")

    period = await ki_service.start_purchase(
        db,
        company_id=context.company.id,
        plan=plan,
        mode=mode,
        user_id=context.membership.user_id,
    )
    base = get_settings().frontend_base_url.rstrip("/")
    try:
        payment = await mollie.create_payment(
            amount=plan.price_incl_vat,
            description=f"Myntos {plan.name}, en måned",
            redirect_url=f"{base}/planer/?betaling={quote(period.reference)}",
            metadata={"reference": period.reference, "plan": plan.code},
        )
    except mollie.MollieError as error:
        raise KiPaymentProviderError(
            "Betalingen kunne ikke startes. Prøv igjen om litt."
        ) from error
    checkout_url = safe_https_url(payment.checkout_url)
    if checkout_url is None:
        raise KiPaymentProviderError("Betalingen kunne ikke startes. Prøv igjen om litt.")
    period.mollie_payment_id = payment.id
    await db.flush()
    return PurchaseResponse(reference=period.reference, checkout_url=checkout_url)


async def _settle(db: DbSession, period: KiPeriod) -> KiPeriod:
    """Ask Mollie about the period's payment and bring the row in line."""
    if period.status != KiPeriodStatus.OPEN.value or period.mollie_payment_id is None:
        return period
    try:
        payment = await mollie.get_payment(period.mollie_payment_id)
    except mollie.MollieError as error:
        raise KiPaymentProviderError("Fikk ikke svar fra Mollie. Prøv igjen om litt.") from error
    try:
        return await ki_service.settle(db, period, payment)
    except ki_service.PaymentMismatchError as error:
        logger.error(
            "Mollie's payment does not match KI purchase %s", period.reference, exc_info=error
        )
        raise KiPaymentProviderError("Betalingen stemmer ikke med kjøpet.") from error


@router.get("/companies/{company_id}/ki/betaling/{reference}")
async def purchase_status(reference: str, context: CurrentCompany, db: DbSession) -> PeriodResponse:
    """Check the status of a Mollie KI plan payment by reference, polling Mollie while still open.

    Reconciles the payment directly against Mollie's API so returning from checkout
    activates the company's KI period immediately even before the webhook arrives.
    Requires ``billing:manage`` (Owner/Admin); closed to API keys. Refusals: 404
    ``ki_payment_not_found``, 502 ``ki_payment_provider``.
    """
    require_permission(context.membership.role, Permission.BILLING_MANAGE)
    period = await ki_service.by_reference(db, company_id=context.company.id, reference=reference)
    if period is None:
        raise KiPaymentNotFoundError("fant ikke kjøpet")
    return _period(await _settle(db, period))


@router.post("/webhooks/mollie")
async def mollie_webhook(request: Request, db: DbSession) -> Response:
    """Receive a server-to-server payment status notification from Mollie.

    Accepts only a payment ``id`` in form data and always re-fetches the payment
    state directly from Mollie using the deployment secret; unverified webhook
    fields are never trusted. Internal webhook route; never callable by sessions
    or API keys.
    """
    form = await request.form()
    payment_id = form.get("id")
    if not isinstance(payment_id, str) or not mollie.is_valid_payment_id(payment_id):
        return Response(status_code=status.HTTP_200_OK)
    period = await ki_service.by_payment(db, payment_id)
    if period is None or not mollie.is_configured():
        return Response(status_code=status.HTTP_200_OK)
    try:
        await _settle(db, period)
    except KiPaymentProviderError as error:
        if isinstance(error.__cause__, ki_service.PaymentMismatchError):
            return Response(status_code=status.HTTP_200_OK)
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(status_code=status.HTTP_200_OK)


# --- Reading a picture or PDF into a KI box -----------------------------------------


class ReadFileResponse(BaseModel):
    text: str = Field(description="What the file says, as plain text. Empty when it says nothing.")
    empty: bool = Field(description="True when nothing readable came back: a blank page, a wall.")


@router.post("/companies/{company_id}/ki/les", openapi_extra=KEY_PREVIEW)
async def read_file(
    context: CurrentCompany, file: Annotated[UploadFile, File()]
) -> ReadFileResponse:
    """Read a picture or a PDF into text, for a KI text box.

    The reading itself is always Løynd's own vision model on its own machines,
    whatever the level, and counts against no plan. Stores nothing.

    409 ``ki_turned_off`` when the company has KI off; 502
    ``ki_model_unavailable`` when this deployment has no model or Løynd did not
    answer.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES

    content = await file.read(MAX_ATTACHMENT_BYTES + 1)
    content_type = bilag_service.validate_document(content)
    filename = file.filename or ""
    if content_type in READ_AS:
        try:
            content = await derived.reading_copy(content)
        except derived.DerivationError as error:
            raise KiModelUnavailableError(
                "Bildet kunne ikke leses. Prøv et annet format."
            ) from error
        stem = filename.rsplit(".", maxsplit=1)[0] if "." in filename else filename
        filename, content_type = f"{stem or 'bilde'}.jpg", READ_AS[content_type]
    try:
        document = await loynd.extract_file(
            content=content, filename=filename, content_type=content_type
        )
    except loynd.LoyndError as error:
        raise KiModelUnavailableError(
            "Vi fikk ikke lest filen nå. Skriv det inn selv, eller prøv igjen."
        ) from error
    return ReadFileResponse(text=document.text.strip(), empty=document.empty)


# --- Front-page KI intent router ----------------------------------------------------


class RouteIntentRequest(BaseModel):
    text: str = Field(
        min_length=1,
        max_length=ki_router.MAX_ROUTER_TEXT_CHARS,
        description=(
            "What the user typed into the front-page «Hva kan jeg hjelpe med?» KI box: "
            "a direct question about their books/deadlines/rules, a request to create an "
            "invoice, quote, payment or manual voucher, an analysis or chart request, or "
            "the task/page they want to open."
        ),
    )
    level: loynd.Level = Field(
        default=loynd.Level.FREE,
        description=(
            "Preferred KI level (`free`, `medium`, `thinking`, `ultra`) used when answering "
            "a question inline on the front page and carried forward to `/ki/` or `/faktura/`. "
            "Intent classification itself runs on `free` (unlimited, zero paid weekly quota "
            "spent) unless only a custom backend level is configured."
        ),
    )


@dataclass
class _RouteIntentSetup:
    """Validated models and logging metadata shared by sync and SSE front-page routing."""

    req_language: Any
    party_names: list[str]
    question_meta: KiQuestionMeta
    fast_inline: bool
    router_req: KiRequest | None
    answer_req: KiRequest | None
    router_model: loynd.Model | None
    answer_model: loynd.Model | None


async def _prepare_route_intent(
    *,
    db: AsyncSession,
    context: CurrentCompany,
    user: CurrentUser,
    payload: RouteIntentRequest,
) -> _RouteIntentSetup:
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")

    req_language = current_language()
    parties = await party_service.list_parties(db, company=context.company)
    party_names = [party.name for party in parties]
    question_meta = KiQuestionMeta(
        surface=KiQuestionSurface.FRONTPAGE,
        text=payload.text,
        company_name=context.company.name,
        user_name=user.full_name,
        party_names=party_names,
        language=req_language,
    )

    router_req: KiRequest | None = None
    answer_req: KiRequest | None = None
    router_model: loynd.Model | None = None
    answer_model: loynd.Model | None = None
    has_custom = await ki_backend.has_active_custom_backend(db, context.company.id)
    fast_inline = ki_router.is_direct_question(payload.text)

    if loynd.is_configured() or has_custom:
        if fast_inline:
            answer_req = await ki_request(
                db, context.company.id, payload.level, question=question_meta
            )
            if answer_req.model.custom is not None or loynd.is_configured():
                answer_model = answer_req.model
        else:
            router_req = await ki_request(db, context.company.id, loynd.Level.FREE)
            if (
                router_req.model.custom is None
                and not loynd.is_configured()
                and payload.level is not loynd.Level.FREE
            ):
                router_req = await ki_request(db, context.company.id, payload.level)
            if router_req.model.custom is not None or loynd.is_configured():
                router_model = router_req.model
            if payload.level is not router_req.resolution.level:
                answer_req = await ki_request(db, context.company.id, payload.level)
                if answer_req.model.custom is not None or loynd.is_configured():
                    answer_model = answer_req.model
            else:
                answer_model = router_model

    return _RouteIntentSetup(
        req_language=req_language,
        party_names=party_names,
        question_meta=question_meta,
        fast_inline=fast_inline,
        router_req=router_req,
        answer_req=answer_req,
        router_model=router_model,
        answer_model=answer_model,
    )


async def _finalize_route_intent(
    *,
    db: AsyncSession,
    context: CurrentCompany,
    user: CurrentUser,
    payload: RouteIntentRequest,
    setup: _RouteIntentSetup,
    decision: ki_router.RouteDecision,
) -> ki_router.RouteDecision:
    if setup.fast_inline and setup.answer_req is not None:
        notices = await setup.answer_req.finish(
            db,
            outcome=decision.kind,
            route_href=decision.href,
            ki_used=decision.ki_used,
        )
        if decision.kind == "inline_answer" and decision.ki_used:
            decision = decision.model_copy(
                update={"ki_level": setup.answer_req.level, "notices": notices}
            )
    elif setup.router_req is not None:
        if decision.kind == "inline_answer" and setup.answer_req is not None:
            await setup.router_req.finish(db)
            setup.answer_req.question = setup.question_meta
            notices = await setup.answer_req.finish(
                db,
                outcome=decision.kind,
                route_href=decision.href,
                ki_used=decision.ki_used,
            )
            if decision.ki_used:
                decision = decision.model_copy(
                    update={"ki_level": setup.answer_req.level, "notices": notices}
                )
        else:
            setup.router_req.question = setup.question_meta
            notices = await setup.router_req.finish(
                db,
                outcome=decision.kind,
                route_href=decision.href,
                ki_used=decision.ki_used,
            )
            if decision.kind == "inline_answer" and decision.ki_used:
                decision = decision.model_copy(
                    update={"ki_level": setup.router_req.level, "notices": notices}
                )
    else:
        await ki_question_log.record(
            db,
            surface=KiQuestionSurface.FRONTPAGE,
            text=payload.text,
            outcome=decision.kind,
            route_href=decision.href,
            ki_level=None,
            ki_used=decision.ki_used,
            language=setup.req_language,
            company_name=context.company.name,
            user_name=user.full_name,
            party_names=setup.party_names,
        )
    return decision


@router.post("/companies/{company_id}/ki/ruter", openapi_extra=KEY_PREVIEW)
async def route_ki_intent(
    payload: RouteIntentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ki_router.RouteDecision:
    """Answer a front-page question inline or return the Myntos destination and prefill data.

    Powers the «Hva kan jeg hjelpe med?» input on the signed-in front page (`/`).
    Returns one of seven structured actions:

    - ``inline_answer``: answers a direct question (for example upcoming deadlines
      including live MVA filing/payment status, unpaid invoices, VAT/bank balance,
      or accounting rules) directly on the front page in ``answer`` (with optional
      model ``thinking`` trace and ``reads_books`` flag), together with verified
      internal page ``links`` (such as ``/frister/``) so the user gets the answer
      immediately and can still click through to the relevant page or move the
      conversation into ``/ki/``. Sets ``ki_level`` and ``notices`` when answered
      by KI.
    - ``ki_chat`` (`/ki/`): for graphs/charts, deeper comparisons, or multi-step
      analysis best explored in the full chat view.
    - ``faktura_fyll`` (`/faktura/`): when the user asks to create or send a sales
      invoice with details (customer, amount, hours, or pasted email), passing the
      text straight into `/faktura/`'s AI auto-fill box.
    - ``tilbud_fyll`` (`/tilbud/`): when the user asks for a quote or order
      confirmation with details, returning a grounded prefill (`tilbud`).
    - ``kontantstrom_fyll`` (`/kontantstrom/`): when the user describes a concrete
      payment, receipt, expense or income, returning validated fields (`kontantstrom`).
    - ``manuelt_bilag_fyll`` (`/manuelt-bilag/`): when the user describes a manual
      journal entry or account reallocation, returning validated lines (`manuelt_bilag`).
    - ``navigate``: when the user wants to open a specific Myntos page from the
      curated route allowlist.

    Never posts, issues, or sends anything (only logs the anonymized, PII-redacted
    prompt text for 30-day product improvement). Falls back cleanly to deterministic
    deadlines answers and Norwegian intent matching when no model is configured or
    Løynd is unreachable (`ki_used: false`). Needs ``ledger:read``; refuses 409
    ``ki_turned_off`` when KI is switched off for the company.
    """
    setup = await _prepare_route_intent(db=db, context=context, user=user, payload=payload)
    decision = await ki_router.route_user_intent(
        db,
        company=context.company,
        text=payload.text,
        today=chat_context.today_oslo(),
        model=setup.router_model if not setup.fast_inline else setup.answer_model,
        answer_model=setup.answer_model,
        language=setup.req_language,
        party_names=setup.party_names,
    )
    return await _finalize_route_intent(
        db=db, context=context, user=user, payload=payload, setup=setup, decision=decision
    )


@router.post("/companies/{company_id}/ki/ruter/strom", openapi_extra=KEY_PREVIEW)
async def stream_route_ki_intent(
    payload: RouteIntentRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> StreamingResponse:
    """Stream front-page AI status phases, thinking traces, and inline answers over SSE.

    Streaming counterpart of ``POST /api/v1/companies/{company_id}/ki/ruter``
    used by the signed-in front page («Hva kan jeg hjelpe med?»). Emits
    Server-Sent Events:

    - ``status``: ``{"fase": "leser_regnskapet" | "tenker", "leser_regnskapet": bool}``
      — ``leser_regnskapet`` is emitted strictly when the question reads the
      company's books; general statutory or rule questions jump straight to
      ``tenker``.
    - ``tenker``: repeated ``{"tekst": "..."}`` frames carrying live reasoning
      text when the chosen model emits thinking tokens.
    - ``delta``: repeated ``{"tekst": "..."}`` frames carrying streamed markdown
      answer text for ``inline_answer`` responses.
    - ``ferdig``: the finalized ``RouteDecision`` JSON (with ``answer``,
      ``thinking``, ``reads_books``, ``links``, ``ki_level``, ``notices``, or
      navigation/prefill payload).
    - ``feil``: ``{"melding": "..."}`` if the stream stops unexpectedly mid-reply.

    Never posts, issues, or sends anything. Needs ``ledger:read``; refuses 409
    ``ki_turned_off`` before opening the stream when KI is switched off.
    """
    setup = await _prepare_route_intent(db=db, context=context, user=user, payload=payload)
    active_paid_req = (
        setup.answer_req
        if setup.answer_req is not None and setup.answer_req.level.is_paid
        else (
            setup.router_req
            if setup.router_req is not None and setup.router_req.level.is_paid
            else None
        )
    )

    async def frames() -> AsyncIterator[str]:
        sem = paid_stream_gate(context.company.id) if active_paid_req is not None else None
        acquired = False
        try:
            if sem is not None:
                await sem.acquire()
                acquired = True
            final_decision: ki_router.RouteDecision | None = None
            async for event in ki_router.stream_route_user_intent(
                db,
                company=context.company,
                text=payload.text,
                today=chat_context.today_oslo(),
                model=setup.router_model if not setup.fast_inline else setup.answer_model,
                answer_model=setup.answer_model,
                language=setup.req_language,
                party_names=setup.party_names,
            ):
                if event.kind == "status" and event.phase is not None:
                    yield _sse_frame(
                        _SSE_STATUS,
                        {"fase": event.phase, "leser_regnskapet": event.reads_books},
                    )
                elif event.kind == "thinking" and event.text:
                    yield _sse_frame(_SSE_THINKING, {"tekst": event.text})
                elif event.kind == "delta" and event.text:
                    yield _sse_frame(_SSE_DELTA, {"tekst": event.text})
                elif event.kind == "decision" and event.decision is not None:
                    final_decision = event.decision

            if final_decision is None:
                yield _sse_frame(
                    _SSE_ERROR,
                    {"melding": "KI svarte ikke akkurat nå. Prøv igjen om litt."},
                )
                return

            finalized = await _finalize_route_intent(
                db=db,
                context=context,
                user=user,
                payload=payload,
                setup=setup,
                decision=final_decision,
            )
            await db.commit()
            yield _sse_frame(_SSE_DONE, finalized)
        except loynd.LoyndError as error:
            await db.rollback()
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                logger.error("KI router stream failed (%s)", type(error).__name__)
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "KI svarte ikke akkurat nå. Prøv igjen om litt."},
            )
        except Exception:
            logger.exception("KI router stream failed mid-response")
            await db.rollback()
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "Noe gikk galt under svaret. Prøv igjen om litt."},
            )
        finally:
            if sem is not None and acquired:
                sem.release()
            for req in (setup.answer_req, setup.router_req):
                if req is not None and not req.finished:
                    await asyncio.shield(req.finish_best_effort(request))

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


# --- KI Chat over the company's books -----------------------------------------------


class ChatThreadSummaryResponse(BaseModel):
    id: int
    title: str
    message_count: int
    preview: str | None
    created_at: datetime
    updated_at: datetime


class ChatMessageResponse(BaseModel):
    id: int
    role: str = Field(description="`user` or `assistant`.")
    content: str
    thinking: str | None = Field(
        default=None,
        description=(
            "Optional model reasoning/thinking trace captured while answering an assistant "
            "message, shown in a collapsible disclosure."
        ),
    )
    level: loynd.Level | None = Field(
        description=(
            "The KI level that answered (`free`, `medium`, `thinking`, `ultra`), on assistant "
            "messages."
        )
    )
    requested_level: loynd.Level | None
    notices: list[str]
    charts: list[Chart] = Field(
        default_factory=list,
        description=(
            "Charts attached to an assistant reply, validated against the Analyse dataset registry "
            "and hydrated live from the company's ledger."
        ),
    )
    proposed_actions: list[chat_actions.ChatActionProposal] = Field(
        default_factory=list,
        description=(
            "Optional confirm-before-creating action proposals (draft sales invoice, draft quote, "
            "preview-verified balanced manual voucher, or cash-flow entry). Nothing is created "
            "or posted until confirmed via POST .../ki/samtaler/{thread_id}/utfor-forslag."
        ),
    )
    created_at: datetime


class ExecuteChatActionRequest(BaseModel):
    """Confirm and execute one proposed action from a KI chat thread."""

    action_id: int | None = Field(
        default=None,
        ge=1,
        description="Id of a persisted proposal from `assistant_message.proposed_actions`.",
    )
    action_type: chat_actions.ChatActionType | None = Field(
        default=None,
        description=(
            "Required when executing an inline payload without `action_id`: "
            "`utkast_faktura`, `utkast_tilbud`, `utkast_manuelt_bilag`, or `utkast_kontantstrom`."
        ),
    )
    payload: dict[str, Any] | None = Field(
        default=None,
        description="Structured proposal payload when executing without `action_id`.",
    )


class ExecuteChatActionResponse(BaseModel):
    """Receipt and deep link returned after confirming a KI chat action proposal."""

    company_id: int
    thread_id: int
    action_id: int
    action_type: chat_actions.ChatActionType
    result_kind: str = Field(
        description="`faktura_utkast`, `tilbud_utkast`, `manuelt_bilag`, or `kontantstrom`."
    )
    result_id: int
    result_label: str
    result_url: str = Field(
        description="Relative Myntos web path to open the created draft/voucher."
    )
    summary: str


class ChatThreadDetailResponse(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[ChatMessageResponse]


class InitialChatTurnRequest(BaseModel):
    """Optional opening user/assistant exchange carried over from the front page."""

    user_content: str = Field(
        min_length=1,
        max_length=4000,
        description="The question the user already asked on the front page.",
    )
    assistant_content: str = Field(
        min_length=1,
        max_length=16000,
        description="The answer already shown to the user, preserved verbatim without re-asking.",
    )
    level: loynd.Level | None = Field(
        default=None,
        description="The KI level that answered (`free`, `medium`, `thinking`, `ultra`), or null.",
    )
    requested_level: loynd.Level | None = Field(
        default=None,
        description="The KI level originally requested by the user, if any.",
    )
    thinking: str | None = Field(
        default=None,
        max_length=ki_chat.MAX_THINKING_CHARS,
        description="Optional thinking/reasoning trace from the original answer.",
    )
    notices: list[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list,
        max_length=10,
        description="Optional quota/fallback notices from the original answer.",
    )


class CreateChatThreadRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    initial_turn: InitialChatTurnRequest | None = Field(
        default=None,
        description=(
            "Optional opening question and answer to move into the new saved thread "
            "(for example when clicking «Fortsett i KI-chat» from the front page) "
            "without re-asking the model or spending weekly quota again."
        ),
    )


class SendChatMessageRequest(BaseModel):
    content: str = Field(
        min_length=1,
        max_length=4000,
        description="The question to ask about this company's books.",
    )
    level: loynd.Level = Field(
        default=loynd.Level.FREE,
        description=(
            "Requested KI level: `free`, `medium`, `thinking`, or `ultra` "
            "(`ultra` requires `pro` or `ekspert`)."
        ),
    )
    current_page: str | None = Field(
        default=None,
        max_length=120,
        description=(
            "Optional site-relative Myntos page path the user is currently viewing "
            "(for example `/faktura/`, `/kontantstrom/`, or `/mva/`). Resolved against "
            "the curated Kontohjelp route catalogue and included in the hidden system "
            "prompt so the assistant gives page-specific help without changing the "
            "saved user message."
        ),
    )
    surface: chat_context.ChatSurface | None = Field(
        default=None,
        description=(
            "Optional UI surface sending the question: `help` when sent from the "
            "in-app help window or `/kontohjelp/` (instructs the hidden system prompt "
            "to answer concisely as a contextual help assistant), or `chat` for full "
            "KI chat."
        ),
    )


class ChatTurnResponse(BaseModel):
    thread: ChatThreadSummaryResponse
    user_message: ChatMessageResponse
    assistant_message: ChatMessageResponse
    ki_level: loynd.Level
    notices: list[str]


def _message_response(
    msg: KiChatMessage,
    *,
    charts: Sequence[Chart] = (),
    proposed_actions: Sequence[chat_actions.ChatActionProposal] = (),
) -> ChatMessageResponse:
    return ChatMessageResponse(
        id=msg.id,
        role=msg.role,
        content=msg.content,
        thinking=msg.thinking,
        level=loynd.Level(msg.level) if msg.level else None,
        requested_level=loynd.Level(msg.requested_level) if msg.requested_level else None,
        notices=[str(item) for item in (msg.notices or [])],
        charts=list(charts),
        proposed_actions=list(proposed_actions),
        created_at=as_utc(msg.created_at),
    )


def _thread_summary(
    thread: KiChatThread, *, message_count: int, preview: str | None
) -> ChatThreadSummaryResponse:
    return ChatThreadSummaryResponse(
        id=thread.id,
        title=thread.title,
        message_count=message_count,
        preview=preview,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
    )


def _sse_frame(name: str, payload: object) -> str:
    body: object = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return f"event: {name}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


@router.get("/companies/{company_id}/ki/samtaler", openapi_extra=KEY_READ)
async def list_chat_threads(
    context: CurrentCompany, db: DbSession
) -> list[ChatThreadSummaryResponse]:
    """List saved KI chat threads (KI-samtaler) for this company, newest activity first.

    Each summary includes thread ``id``, ``title``, ``message_count``, a short
    text ``preview``, and timestamps. Fetch the full conversation and live charts
    with ``GET /api/v1/companies/{company_id}/ki/samtaler/{thread_id}``. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await ki_chat.list_threads(db, company_id=context.company.id)
    return [
        _thread_summary(item.thread, message_count=item.message_count, preview=item.preview)
        for item in items
    ]


@router.post(
    "/companies/{company_id}/ki/samtaler",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en KI-samtale"),
)
async def create_chat_thread(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: CreateChatThreadRequest | None = None,
) -> ChatThreadDetailResponse:
    """Create a new saved KI chat thread for this company.

    Optionally accepts ``initial_turn`` to seed the new thread with an already-
    answered front-page question and reply (carrying over its thinking trace,
    level, and notices) so continuing in ``/ki/`` preserves the conversation
    without re-asking the model.

    Refuses 409 ``ki_turned_off`` when KI is switched off for the company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    from myntos.core.i18n import current_language

    thread = await ki_chat.create_thread(
        db,
        company_id=context.company.id,
        user_id=user.id,
        title=payload.title if payload is not None else None,
        language=current_language(),
    )
    seeded_messages: list[ChatMessageResponse] = []
    if payload is not None and payload.initial_turn is not None:
        turn = payload.initial_turn
        user_msg, assistant_msg = await ki_chat.seed_initial_turn(
            db,
            thread=thread,
            user_content=turn.user_content,
            assistant_content=turn.assistant_content,
            user_id=user.id,
            level=turn.level.value if turn.level is not None else None,
            requested_level=(
                turn.requested_level.value if turn.requested_level is not None else None
            ),
            thinking=turn.thinking,
            notices=turn.notices,
        )
        seeded_messages = [_message_response(user_msg), _message_response(assistant_msg)]
    return ChatThreadDetailResponse(
        id=thread.id,
        title=thread.title,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
        messages=seeded_messages,
    )


@router.get("/companies/{company_id}/ki/samtaler/{thread_id}", openapi_extra=KEY_READ)
async def get_chat_thread(
    thread_id: int, context: CurrentCompany, db: DbSession
) -> ChatThreadDetailResponse:
    """Read one saved KI chat thread and every message in it.

    Charts stored on assistant messages are hydrated live from the company's
    books via the Analyse dataset registry (while KI is off, datasets requiring
    KI tags are omitted), and any structured action proposals attached to
    assistant messages include their current confirmation/execution state.
    404 ``ki_chat_thread_not_found`` if the thread does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    thread = await ki_chat.get_thread(db, company_id=context.company.id, thread_id=thread_id)
    messages = await ki_chat.list_messages(db, company_id=context.company.id, thread_id=thread.id)
    actions_by_msg = await ki_chat.load_actions_for_messages(
        db, company_id=context.company.id, message_ids=[m.id for m in messages]
    )
    rendered: list[ChatMessageResponse] = []
    for msg in messages:
        hydrated: list[Chart] = []
        if msg.role == "assistant" and msg.charts:
            pairs = await chat_charts.hydrate_charts(
                db, context.company, msg.charts, id_prefix=f"chat-{msg.id}"
            )
            hydrated = [chart for _, chart in pairs]
        rendered.append(
            _message_response(
                msg,
                charts=hydrated,
                proposed_actions=actions_by_msg.get(msg.id, ()),
            )
        )
    return ChatThreadDetailResponse(
        id=thread.id,
        title=thread.title,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
        messages=rendered,
    )


@router.delete(
    "/companies/{company_id}/ki/samtaler/{thread_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en KI-samtale"),
)
async def delete_chat_thread(thread_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """Delete one saved KI chat thread and its messages.

    404 ``ki_chat_thread_not_found`` if the thread does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await ki_chat.delete_thread(db, company_id=context.company.id, thread_id=thread_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@dataclass
class _ChatTurnSetup:
    """Validated thread, history, model request, and books-need flag for one chat turn."""

    thread: KiChatThread
    prior: list[KiChatMessage]
    req: KiRequest
    history: list[tuple[str, str]]
    recent_questions: list[str]
    party_names: list[str]
    req_language: Any
    reads_books: bool


async def _prepare_chat_setup(
    *,
    db: AsyncSession,
    context: CurrentCompany,
    user: CurrentUser,
    thread_id: int,
    payload: SendChatMessageRequest,
) -> _ChatTurnSetup:
    """Validate KI state, load thread + history, resolve level, and decide if books are needed."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    # Look up the thread scoped to this company before checking model availability
    # so cross-company thread ids always answer 404 rather than leaking 502.
    thread = await ki_chat.get_thread(db, company_id=context.company.id, thread_id=thread_id)
    has_custom = await ki_backend.has_active_custom_backend(db, context.company.id)
    if not loynd.is_configured() and not has_custom:
        raise KiModelUnavailableError("KI-modellen er ikke tilgjengelig i denne installasjonen.")
    prior = await ki_chat.list_messages(db, company_id=context.company.id, thread_id=thread.id)
    actions_by_msg = await ki_chat.load_actions_for_messages(
        db, company_id=context.company.id, message_ids=[m.id for m in prior]
    )
    party_names = [p.name for p in await party_service.list_parties(db, company=context.company)]
    req_language = current_language()
    req = await ki_request(
        db,
        context.company.id,
        payload.level,
        question=KiQuestionMeta(
            surface=KiQuestionSurface.HELP if payload.surface == "help" else KiQuestionSurface.CHAT,
            text=payload.content,
            route_href=payload.current_page
            or ("/kontohjelp/" if payload.surface == "help" else "/ki/"),
            company_name=context.company.name,
            user_name=user.full_name,
            party_names=party_names,
            language=req_language,
        ),
    )
    if req.model.custom is None and not loynd.is_configured():
        raise KiModelUnavailableError(
            "Valgt KI-nivå er ikke satt opp på din egne KI-backend, og innebygd Løynd er ikke "
            "aktivert i denne installasjonen."
        )

    recent_questions = [m.content for m in prior if m.role == "user"]
    reads_books = chat_context.question_needs_books(
        payload.content, recent_questions=recent_questions, party_names=party_names
    )
    history = ki_chat.history_pairs(prior, actions_by_message=actions_by_msg)
    return _ChatTurnSetup(
        thread=thread,
        prior=prior,
        req=req,
        history=history,
        recent_questions=recent_questions,
        party_names=party_names,
        req_language=req_language,
        reads_books=reads_books,
    )


@router.post(
    "/companies/{company_id}/ki/samtaler/{thread_id}/meldinger",
    openapi_extra=key_write("sende en melding i KI-chat"),
)
async def send_chat_message(
    thread_id: int,
    payload: SendChatMessageRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ChatTurnResponse:
    """Ask a question about this company's books in a saved KI chat thread.

    Reads a fresh structured snapshot of the company's ledger, invoices,
    deadlines, and relevant vouchers whenever the question concerns the
    company's books (general statutory/rule questions skip ledger reads), then
    answers at the requested KI level (falling back to ``free`` with a notice
    when the company has no active plan or has reached its weekly quota). Paid
    answers count against the company's weekly quota. When the assistant
    requests charts from the Analyse dataset registry or proposes a
    confirm-before-creating action (``utkast_faktura``, ``utkast_tilbud``,
    ``utkast_manuelt_bilag``, ``utkast_kontantstrom``), the backend validates
    each item server-side and returns them in ``assistant_message.charts`` and
    ``assistant_message.proposed_actions``.

    Refuses 404 ``ki_chat_thread_not_found``, 409 ``ki_turned_off``, or 502
    ``ki_model_unavailable``.
    """
    setup = await _prepare_chat_setup(
        db=db, context=context, user=user, thread_id=thread_id, payload=payload
    )
    thread, prior, req, history = setup.thread, setup.prior, setup.req, setup.history
    system_prompt = await chat_context.build_system_prompt(
        db,
        company=context.company,
        question=payload.content,
        recent_questions=setup.recent_questions,
        current_page=payload.current_page,
        surface=payload.surface,
        language=setup.req_language,
        include_books=setup.reads_books,
        party_names=setup.party_names,
    )
    try:
        answer = await req.model.complete(
            system=system_prompt,
            prompt=payload.content.strip(),
            max_tokens=_CHAT_MAX_TOKENS,
            history=history,
        )
    except loynd.LoyndError as error:
        raise KiModelUnavailableError("KI svarte ikke akkurat nå. Prøv igjen om litt.") from error

    today = chat_context.today_oslo()
    content_without_charts, specs = chat_charts.extract_charts(
        answer, today=today, ki_enabled=context.company.ki_enabled
    )
    clean_content, validated_actions = await chat_actions.extract_and_validate_actions(
        db,
        company=context.company,
        raw_answer=content_without_charts,
        today=today,
    )
    hydrated_pairs = await chat_charts.hydrate_charts(
        db, context.company, specs, id_prefix="chat-tmp"
    )
    stored_specs = [spec.model_dump(mode="json") for spec, _ in hydrated_pairs]

    user_msg = await ki_chat.add_user_message(
        db,
        thread=thread,
        content=payload.content,
        requested_level=payload.level.value,
        user_id=user.id,
    )
    chat_outcome = (
        "action_proposal" if validated_actions else ("chart" if stored_specs else "answered")
    )
    notices = await req.finish(db, outcome=chat_outcome)
    assistant_msg = await ki_chat.add_assistant_message(
        db,
        thread=thread,
        content=clean_content,
        level=req.level.value,
        requested_level=payload.level.value,
        tokens_used=req.model.usage.total,
        cost_nok=req.cost_nok,
        notices=notices,
        charts=stored_specs,
        thinking=req.model.last_thinking,
    )
    saved_actions = await ki_chat.save_proposed_actions(
        db,
        company_id=context.company.id,
        thread_id=thread.id,
        message_id=assistant_msg.id,
        proposals=validated_actions,
    )
    final_charts = [
        chart.model_copy(update={"id": f"chat-{assistant_msg.id}-{idx}-{spec.datasett}"})
        for idx, (spec, chart) in enumerate(hydrated_pairs)
    ]
    preview = " ".join(assistant_msg.content.split()).strip()[:120]
    if not preview and stored_specs:
        preview = chat_charts.preview_for_charts(stored_specs)
    elif not preview and saved_actions:
        preview = ki_chat.preview_for_actions(saved_actions)
    return ChatTurnResponse(
        thread=_thread_summary(thread, message_count=len(prior) + 2, preview=preview),
        user_message=_message_response(user_msg),
        assistant_message=_message_response(
            assistant_msg, charts=final_charts, proposed_actions=saved_actions
        ),
        ki_level=req.level,
        notices=notices,
    )


@router.post(
    "/companies/{company_id}/ki/samtaler/{thread_id}/meldinger/strom",
    openapi_extra=key_write("sende en melding i KI-chat"),
)
async def stream_chat_message(
    thread_id: int,
    payload: SendChatMessageRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> StreamingResponse:
    """Ask a question about this company's books and stream the reply as SSE.

    Same grounding, level resolution, Analyse-backed charts, confirm-before-creating
    action proposals, and weekly quota counting as
    ``POST …/ki/samtaler/{thread_id}/meldinger``, delivered as Server-Sent Events:
    ``start`` (saved user message, resolved level, and ``reads_books`` flag),
    ``status`` phase updates (``leser_regnskapet`` strictly while reading the
    ledger, then ``tenker`` while the model reasons), optional ``tenker`` frames
    (``{"tekst": ...}``) streaming live reasoning traces, repeated ``delta``
    frames (``{"tekst": ...}``), zero or more ``diagram`` frames (validated
    ``Chart`` objects), zero or more ``forslag`` frames (validated action
    proposals), and ``ferdig`` (saved turn with final ``assistant_message``,
    including persisted ``thinking``, ``charts``, and ``proposed_actions``,
    final level, and notices), or ``feil`` if the model stops answering
    mid-stream.

    Refusals (404 ``ki_chat_thread_not_found``, 409 ``ki_turned_off``, 502
    ``ki_model_unavailable``) happen before the stream opens.
    """
    setup = await _prepare_chat_setup(
        db=db, context=context, user=user, thread_id=thread_id, payload=payload
    )
    thread, prior, req, history = setup.thread, setup.prior, setup.req, setup.history
    user_msg = await ki_chat.add_user_message(
        db,
        thread=thread,
        content=payload.content,
        requested_level=payload.level.value,
        user_id=user.id,
    )
    await db.commit()
    prior_count = len(prior)
    prompt_text = payload.content.strip()
    today = chat_context.today_oslo()

    async def frames() -> AsyncIterator[str]:
        chart_filter = chat_charts.ChartStreamFilter()
        action_filter = chat_actions.ActionStreamFilter()
        text_chunks: list[str] = []
        thinking_chunks: list[str] = []
        thinking_len = 0
        live_pairs: list[tuple[chat_charts.ChatChartRequest, Chart]] = []
        live_actions: list[chat_actions.ChatActionProposal] = []
        seen_keys: set[tuple[object, ...]] = set()

        async def handle_action_step(step: chat_actions.ActionStreamStep) -> AsyncIterator[str]:
            if step.text:
                text_chunks.append(step.text)
                yield _sse_frame(_SSE_DELTA, {"tekst": step.text})
            for raw_action in step.action_blocks:
                if len(live_actions) >= chat_actions.MAX_ACTIONS_PER_MESSAGE:
                    continue
                proposal = await chat_actions.validate_action_block(
                    db, company=context.company, raw_block=raw_action, today=today
                )
                if proposal is None:
                    continue
                live_actions.append(proposal)
                yield _sse_frame(_SSE_ACTION, proposal)

        async def handle_chart_step(step: chat_charts.StreamStep) -> AsyncIterator[str]:
            if step.text:
                async for frame in handle_action_step(action_filter.feed(step.text)):
                    yield frame
            for raw_block in step.diagram_blocks:
                if len(live_pairs) >= chat_charts.MAX_CHARTS_PER_MESSAGE:
                    continue
                spec = chat_charts.parse_chart_request(
                    raw_block, today=today, ki_enabled=context.company.ki_enabled
                )
                if spec is None:
                    continue
                key = spec.dedupe_key()
                if key in seen_keys:
                    continue
                chart = await chat_charts.build_chart(
                    db,
                    context.company,
                    spec,
                    chart_id=f"chat-live-{len(live_pairs)}-{spec.datasett}",
                )
                if chart is None:
                    continue
                seen_keys.add(key)
                live_pairs.append((spec, chart))
                yield _sse_frame(_SSE_CHART, chart)

        sem = paid_stream_gate(context.company.id) if req.level.is_paid else None
        acquired = False
        try:
            if sem is not None:
                await sem.acquire()
                acquired = True
            yield _sse_frame(
                _SSE_START,
                {
                    "thread_id": thread.id,
                    "thread_title": thread.title,
                    "user_message": _message_response(user_msg).model_dump(mode="json"),
                    "ki_level": req.level.value,
                    "reads_books": setup.reads_books,
                },
            )
            if setup.reads_books:
                yield _sse_frame(
                    _SSE_STATUS, {"fase": "leser_regnskapet", "leser_regnskapet": True}
                )
            system_prompt = await chat_context.build_system_prompt(
                db,
                company=context.company,
                question=payload.content,
                recent_questions=setup.recent_questions,
                current_page=payload.current_page,
                surface=payload.surface,
                today=today,
                language=setup.req_language,
                include_books=setup.reads_books,
                party_names=setup.party_names,
            )
            yield _sse_frame(_SSE_STATUS, {"fase": "tenker", "leser_regnskapet": False})
            async for chunk in req.model.stream_events(
                system=system_prompt,
                prompt=prompt_text,
                max_tokens=_CHAT_MAX_TOKENS,
                history=history,
            ):
                if chunk.kind == "reasoning":
                    if thinking_len < ki_chat.MAX_THINKING_CHARS:
                        piece = chunk.text[: ki_chat.MAX_THINKING_CHARS - thinking_len]
                        thinking_chunks.append(piece)
                        thinking_len += len(piece)
                    yield _sse_frame(_SSE_THINKING, {"tekst": chunk.text})
                else:
                    async for frame in handle_chart_step(chart_filter.feed(chunk.text)):
                        yield frame
            async for frame in handle_chart_step(chart_filter.finish()):
                yield frame
            async for frame in handle_action_step(action_filter.finish()):
                yield frame

            answer = chat_charts.clean_markdown("".join(text_chunks))
            if not answer and not live_pairs and not live_actions:
                logger.warning("KI chat model returned an empty reply")
                yield _sse_frame(
                    _SSE_ERROR,
                    {"melding": "KI ga et tomt svar. Prøv å stille spørsmålet på nytt."},
                )
                return
            stored_specs = [spec.model_dump(mode="json") for spec, _ in live_pairs]
            stream_outcome = (
                "action_proposal" if live_actions else ("chart" if stored_specs else "answered")
            )
            notices = await req.finish(db, outcome=stream_outcome)
            thinking_text = "".join(thinking_chunks).strip() or None
            assistant_msg = await ki_chat.add_assistant_message(
                db,
                thread=thread,
                content=answer,
                level=req.level.value,
                requested_level=payload.level.value,
                tokens_used=req.model.usage.total,
                cost_nok=req.cost_nok,
                notices=notices,
                charts=stored_specs,
                thinking=thinking_text,
            )
            saved_actions = await ki_chat.save_proposed_actions(
                db,
                company_id=context.company.id,
                thread_id=thread.id,
                message_id=assistant_msg.id,
                proposals=live_actions,
            )
            await db.commit()
            final_charts = [
                chart.model_copy(update={"id": f"chat-{assistant_msg.id}-{idx}-{spec.datasett}"})
                for idx, (spec, chart) in enumerate(live_pairs)
            ]
            preview = " ".join(assistant_msg.content.split()).strip()[:120]
            if not preview and stored_specs:
                preview = chat_charts.preview_for_charts(stored_specs)
            elif not preview and saved_actions:
                preview = ki_chat.preview_for_actions(saved_actions)
            done = ChatTurnResponse(
                thread=_thread_summary(thread, message_count=prior_count + 2, preview=preview),
                user_message=_message_response(user_msg),
                assistant_message=_message_response(
                    assistant_msg, charts=final_charts, proposed_actions=saved_actions
                ),
                ki_level=req.level,
                notices=notices,
            )
            yield _sse_frame(_SSE_DONE, done)
        except loynd.LoyndError as error:
            await db.rollback()
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                # Omit exc_info because LoyndError messages may echo prompt/company text.
                logger.error("KI chat stream failed (%s)", type(error).__name__)
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "KI svarte ikke akkurat nå. Prøv igjen om litt."},
            )
        except Exception:
            logger.exception("KI chat stream failed mid-response")
            await db.rollback()
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "Noe gikk galt under svaret. Prøv igjen om litt."},
            )
        finally:
            if sem is not None and acquired:
                sem.release()
            if not req.finished:
                await asyncio.shield(req.finish_best_effort(request))

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/companies/{company_id}/ki/samtaler/{thread_id}/utfor-forslag",
    status_code=status.HTTP_201_CREATED,
    summary="Utfør et godkjent handlingsforslag fra KI-chat",
    openapi_extra=key_post("utføre et godkjent forslag fra KI-chat"),
)
async def execute_chat_proposal(
    thread_id: int,
    payload: ExecuteChatActionRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ExecuteChatActionResponse:
    """Confirm and execute one structured action proposal inside a KI chat thread.

    Supports ``utkast_faktura`` (draft sales invoice only — never issues or sends
    EHF), ``utkast_tilbud`` (draft quote only), ``utkast_manuelt_bilag``
    (balanced manual voucher with open period-lock check), and
    ``utkast_kontantstrom`` (cash-flow entry with open period-lock check).
    Validates company and thread ownership (404 ``ki_chat_thread_not_found`` /
    ``chat_action_not_found``), prevents double-execution of a persisted
    ``action_id`` (409 ``chat_action_already_executed``), logs execution in
    ``ki_chat_action``, and returns a direct link to the created draft or voucher.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    thread = await ki_chat.get_thread(db, company_id=context.company.id, thread_id=thread_id)
    result = await chat_actions.execute_chat_action(
        db,
        company=context.company,
        user=user,
        thread=thread,
        action_id=payload.action_id,
        action_type=payload.action_type,
        payload=payload.payload,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        today=chat_context.today_oslo(),
    )
    return ExecuteChatActionResponse(
        company_id=context.company.id,
        thread_id=thread.id,
        action_id=result.action_id,
        action_type=result.action_type,
        result_kind=result.result_kind,
        result_id=result.result_id,
        result_label=result.result_label,
        result_url=result.result_url,
        summary=result.summary,
    )
