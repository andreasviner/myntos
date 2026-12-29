"""Opt-in automatic posting of incoming invoices & EHF line-level coding (#46).

Routes under ``/api/v1/companies/{company_id}/autopost``:

- ``GET  .../innstillinger``: Read the company's opt-in switch and safety gates (``KEY_READ``).
- ``PUT  .../innstillinger``: Update the opt-in switch and thresholds (human-only,
  ``organization:manage``, closed to agent keys per docs/agents-and-api.md rule 5).
- ``GET  .../regler``: List supplier and EHF line-keyword coding rules (``KEY_READ``).
- ``POST .../regler``: Create a supplier or EHF line-keyword rule (``key_write``).
- ``PATCH .../regler/{rule_id}``: Update a coding rule (``key_write``).
- ``DELETE .../regler/{rule_id}``: Delete a coding rule (``key_write``).
- ``GET  .../forhandsvis``: Read-only coding & hold-reason preview for all unbooked
  Mottatt items, working even while automatic posting is switched off (``KEY_READ``).
- ``POST .../kjor``: Run automatic posting across eligible unbooked EHF/email items
  (``key_post``; refuses 409 ``autopost_disabled`` while the opt-in switch is off).
- ``GET  .../logg``: Audit log of every booked, held-back, or failed item (``KEY_READ``).
"""

from __future__ import annotations

import time
from collections import deque
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_mottak_mail,
    key_post,
    key_write,
)
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.mottak import autopost as autopost_service
from myntos.domain.mottak.autopost_models import (
    AutopostAuditEntry,
    AutopostCodingSource,
    AutopostDecision,
    AutopostSettings,
    AutopostSourceKind,
    SupplierCodingRule,
)
from myntos.domain.webhooks import service as webhook_service

router = APIRouter(tags=["autopost"])

_MAX_AUTOPOST_AMOUNT_NOK = Decimal("10000000.00")
_MAX_PG_INT32 = 2_147_483_647
RuleIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]


def _has_any_matcher(orgnr: str | None, name: str | None, keyword: str | None) -> bool:
    return any((v or "").strip() for v in (orgnr, name, keyword))


_MATCHER_FIELDS = frozenset({"supplier_orgnr", "supplier_name_contains", "line_keyword"})


def _reject_nul[T: str | None](value: T) -> T:
    if value is not None and "\x00" in value:
        raise ValueError("feltet inneholder ugyldige tegn")
    return value


def _validate_non_blank_field[T: str | None](value: T) -> T:
    _reject_nul(value)
    if value is not None and not value.strip():
        raise ValueError("feltet kan ikke være tomt")
    return value


def _validate_optional_orgnr(value: str | None) -> str | None:
    _reject_nul(value)
    if value is None or not value.strip():
        return None
    try:
        return validate_orgnr(value)
    except InvalidOrgnrError as error:
        raise ValueError(str(error)) from error


NoNulText = AfterValidator(_reject_nul)
NonBlankRequired = AfterValidator(_validate_non_blank_field)
OptionalOrgnr = Annotated[
    str | None, Field(max_length=24), AfterValidator(_validate_optional_orgnr)
]


# --- Schemas -------------------------------------------------------------------------


class AutopostSettingsResponse(BaseModel):
    """Per-company opt-in switch and safety thresholds for automatic invoice posting."""

    company_id: int
    enabled: bool = Field(
        description=(
            "Strictly opt-in switch (false by default). When false, POST .../autopost/kjor "
            "refuses with 409 autopost_disabled while GET .../autopost/forhandsvis still previews."
        )
    )
    min_confidence: Decimal = Field(
        description="Minimum confidence threshold (0.500 to 1.000, default 0.920)."
    )
    max_auto_amount_nok: Decimal = Field(
        description="Maximum NOK gross invoice amount eligible for automatic posting."
    )
    require_supplier_rule: bool = Field(
        description=(
            "When true, only invoices matched by explicit supplier/line rules can auto-post. "
            "When false and company KI is enabled, Løynd may code unmatched lines."
        )
    )
    require_vat_registered_supplier: bool = Field(
        description=(
            "When true, invoices claiming deductible input VAT are checked against "
            "Brønnøysundregistrene (Merverdiavgiftsregisteret) under merverdiavgiftsloven § 8-1."
        )
    )
    book_as_supplier_invoice: bool = Field(
        description=(
            "When true (default), books unpaid supplier invoices on account 2400 "
            "(Leverandørgjeld) in journal KJOP. When false, books single-line cash-flow vouchers."
        )
    )
    ki_enabled: bool = Field(
        description="Whether the company's global KI switch is currently turned on."
    )
    updated_at: datetime


class UpdateAutopostSettingsRequest(BaseModel):
    """Human-only update of opt-in automatic invoice posting policy."""

    enabled: bool | None = None
    min_confidence: Decimal | None = Field(default=None, ge=Decimal("0.500"), le=Decimal("1.000"))
    max_auto_amount_nok: Decimal | None = Field(
        default=None, ge=Decimal("0.01"), le=_MAX_AUTOPOST_AMOUNT_NOK
    )
    require_supplier_rule: bool | None = None
    require_vat_registered_supplier: bool | None = None
    book_as_supplier_invoice: bool | None = None


class SupplierCodingRuleResponse(BaseModel):
    """One deterministic supplier or EHF line-keyword coding rule."""

    id: int
    company_id: int
    priority: int
    supplier_orgnr: str | None
    supplier_name_contains: str | None
    line_keyword: str | None
    account_number: str
    tax_code: str
    dimension_value_id: int | None
    max_amount_nok: Decimal | None
    active: bool
    created_at: datetime


class CreateSupplierCodingRuleRequest(BaseModel):
    """Create a deterministic supplier or EHF line-level coding rule."""

    priority: int = Field(
        default=100,
        ge=1,
        le=10000,
        description="Lower number runs first when multiple rules match.",
    )
    supplier_orgnr: OptionalOrgnr = Field(
        default=None,
        description="Optional 9-digit Norwegian organisasjonsnummer (mod-11 checked).",
    )
    supplier_name_contains: Annotated[str | None, NoNulText] = Field(
        default=None,
        max_length=160,
        description="Optional case-insensitive substring matched against supplier name.",
    )
    line_keyword: Annotated[str | None, NoNulText] = Field(
        default=None,
        max_length=120,
        description=(
            "Optional case-insensitive substring matched against individual EHF invoice line "
            "descriptions so different lines on one EHF map to different accounts/VAT/dimensions."
        ),
    )
    account_number: Annotated[str, NonBlankRequired] = Field(
        min_length=1,
        max_length=32,
        description="Active NS 4102 purchase/cost account number (for example 6810, 6100, 4000).",
    )
    tax_code: Annotated[str, NonBlankRequired] = Field(
        min_length=1,
        max_length=16,
        description="Purchase SAF-T VAT code (for example 1, 11, 13, 0, 81, 86).",
    )
    dimension_value_id: int | None = Field(
        default=None,
        ge=1,
        le=_MAX_PG_INT32,
        description="Optional active department/project dimension value belonging to this company.",
    )
    max_amount_nok: Decimal | None = Field(
        default=None,
        ge=Decimal("0.01"),
        le=_MAX_AUTOPOST_AMOUNT_NOK,
        description="Optional NOK invoice gross cap for this rule (0.01 to 10 000 000.00 kr).",
    )
    active: bool = True

    @model_validator(mode="after")
    def _require_at_least_one_matcher(self) -> CreateSupplierCodingRuleRequest:
        if not _has_any_matcher(
            self.supplier_orgnr, self.supplier_name_contains, self.line_keyword
        ):
            raise ValueError(
                "oppgi minst organisasjonsnummer, leverandørnavn eller nøkkelord for fakturalinje"
            )
        return self


class UpdateSupplierCodingRuleRequest(BaseModel):
    """Patch fields on an existing supplier or EHF line-keyword coding rule."""

    priority: int | None = Field(default=None, ge=1, le=10000)
    supplier_orgnr: OptionalOrgnr = None
    supplier_name_contains: Annotated[str | None, NoNulText] = Field(default=None, max_length=160)
    line_keyword: Annotated[str | None, NoNulText] = Field(default=None, max_length=120)
    account_number: Annotated[str | None, NonBlankRequired] = Field(
        default=None, min_length=1, max_length=32
    )
    tax_code: Annotated[str | None, NonBlankRequired] = Field(
        default=None, min_length=1, max_length=16
    )
    dimension_value_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    max_amount_nok: Decimal | None = Field(
        default=None, ge=Decimal("0.01"), le=_MAX_AUTOPOST_AMOUNT_NOK
    )
    active: bool | None = None

    @model_validator(mode="after")
    def _reject_clearing_all_matchers(self) -> UpdateSupplierCodingRuleRequest:
        if _MATCHER_FIELDS.issubset(self.model_fields_set) and not _has_any_matcher(
            self.supplier_orgnr, self.supplier_name_contains, self.line_keyword
        ):
            raise ValueError(
                "regelen må ha minst organisasjonsnummer, leverandørnavn eller nøkkelord"
            )
        return self


class AutopostCodedLineResponse(BaseModel):
    """Proposed coding for one incoming invoice line."""

    model_config = ConfigDict(from_attributes=True)

    line_id: str
    description: str
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str | None
    tax_code: str | None
    dimension_value_id: int | None
    matched_rule_id: int | None
    confidence: Decimal
    source: AutopostCodingSource | None
    note: str


class AutopostPreviewItemResponse(BaseModel):
    """Read-only preview of proposed coding and safety-gate hold reasons for one invoice."""

    model_config = ConfigDict(from_attributes=True)

    source_kind: AutopostSourceKind
    source_id: int
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    supplier_name: str
    supplier_orgnr: str | None
    currency: str
    amount_nok: Decimal
    is_credit_note: bool
    eligible: bool
    confidence: Decimal
    coding_source: AutopostCodingSource
    primary_rule_id: int | None
    hold_reasons: list[str]
    lines: list[AutopostCodedLineResponse]


class AutopostPreviewResponse(BaseModel):
    """Read-only automatic posting preview across all unbooked Mottatt documents."""

    company_id: int
    settings_enabled: bool
    eligible_count: int
    held_count: int
    items: list[AutopostPreviewItemResponse]


class RunAutopostRequest(BaseModel):
    """Optional scope filter when triggering an automatic posting batch."""

    source_kind: AutopostSourceKind | None = Field(
        default=None,
        description="Optional channel filter: `ehf` or `epost`. Omit to process both.",
    )
    ehf_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] | None = Field(
        default=None,
        max_length=200,
        description="Optional list of specific incoming EHF ids to evaluate/post.",
    )
    mail_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] | None = Field(
        default=None,
        max_length=200,
        description="Optional list of specific incoming email attachment ids to evaluate/post.",
    )


class AutopostAuditEntryResponse(BaseModel):
    """One recorded automatic posting decision (booked, held back, or failed)."""

    id: int
    company_id: int
    source_kind: AutopostSourceKind
    source_id: int
    supplier_name: str
    amount_nok: Decimal
    decision: AutopostDecision
    confidence: Decimal
    coding_source: AutopostCodingSource
    reason: str
    transaction_pk: int | None
    supplier_invoice_id: int | None
    matched_rule_id: int | None
    created_at: datetime


class AutopostRunResponse(BaseModel):
    """Summary and per-invoice audit trail produced by one automatic posting run."""

    company_id: int
    booked_count: int
    held_count: int
    failed_count: int
    entries: list[AutopostAuditEntryResponse]


# --- Serializers ---------------------------------------------------------------------


def _settings_response(
    row: AutopostSettings, *, company_id: int, ki_enabled: bool
) -> AutopostSettingsResponse:
    return AutopostSettingsResponse(
        company_id=company_id,
        enabled=row.enabled,
        min_confidence=row.min_confidence,
        max_auto_amount_nok=row.max_auto_amount_nok,
        require_supplier_rule=row.require_supplier_rule,
        require_vat_registered_supplier=row.require_vat_registered_supplier,
        book_as_supplier_invoice=row.book_as_supplier_invoice,
        ki_enabled=ki_enabled,
        updated_at=as_utc(row.updated_at),
    )


def _rule_response(rule: SupplierCodingRule) -> SupplierCodingRuleResponse:
    return SupplierCodingRuleResponse(
        id=rule.id,
        company_id=rule.company_id,
        priority=rule.priority,
        supplier_orgnr=rule.supplier_orgnr,
        supplier_name_contains=rule.supplier_name_contains,
        line_keyword=rule.line_keyword,
        account_number=rule.account_number,
        tax_code=rule.tax_code,
        dimension_value_id=rule.dimension_value_id,
        max_amount_nok=rule.max_amount_nok,
        active=rule.active,
        created_at=as_utc(rule.created_at),
    )


def _audit_response(entry: AutopostAuditEntry) -> AutopostAuditEntryResponse:
    return AutopostAuditEntryResponse(
        id=entry.id,
        company_id=entry.company_id,
        source_kind=AutopostSourceKind(entry.source_kind),
        source_id=entry.source_id,
        supplier_name=entry.supplier_name,
        amount_nok=entry.amount_nok,
        decision=AutopostDecision(entry.decision),
        confidence=entry.confidence,
        coding_source=AutopostCodingSource(entry.coding_source),
        reason=entry.reason,
        transaction_pk=entry.transaction_pk,
        supplier_invoice_id=entry.supplier_invoice_id,
        matched_rule_id=entry.matched_rule_id,
        created_at=as_utc(entry.created_at),
    )


# --- Routes --------------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/autopost/innstillinger",
    summary="Hent innstillinger for automatisk bokføring",
    openapi_extra=KEY_READ,
)
async def get_autopost_settings(context: CurrentCompany, db: DbSession) -> AutopostSettingsResponse:
    """Read the company's opt-in automatic invoice posting settings and safety thresholds.

    Automatic posting is always disabled by default (``enabled=false``) for every
    Norwegian company until an owner or administrator opts in via the web app.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await autopost_service.get_settings(db, company=context.company)
    return _settings_response(
        row,
        company_id=context.company.id,
        ki_enabled=context.company.ki_enabled,
    )


@router.put(
    "/companies/{company_id}/autopost/innstillinger",
    summary="Oppdater innstillinger for automatisk bokføring",
)
async def update_autopost_settings(
    payload: UpdateAutopostSettingsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AutopostSettingsResponse:
    """Update the company's opt-in automatic posting policy and safety thresholds.

    Human-only (``organization:manage``, Owner or Administrator) and closed to
    agent keys: toggling automatic posting or relaxing confidence/amount/VAT
    safety gates is a company-level bookkeeping control decision.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    row = await autopost_service.update_settings(
        db,
        company=context.company,
        user_id=user.id,
        enabled=payload.enabled,
        min_confidence=payload.min_confidence,
        max_auto_amount_nok=payload.max_auto_amount_nok,
        require_supplier_rule=payload.require_supplier_rule,
        require_vat_registered_supplier=payload.require_vat_registered_supplier,
        book_as_supplier_invoice=payload.book_as_supplier_invoice,
    )
    return _settings_response(
        row,
        company_id=context.company.id,
        ki_enabled=context.company.ki_enabled,
    )


@router.get(
    "/companies/{company_id}/autopost/regler",
    summary="List leverandør- og linjeregler for automatisk bokføring",
    openapi_extra=KEY_READ,
)
async def list_autopost_rules(
    context: CurrentCompany,
    db: DbSession,
    bare_aktive: Annotated[bool, Query(description="Returner bare aktive regler.")] = False,
) -> list[SupplierCodingRuleResponse]:
    """List deterministic supplier and EHF line-keyword coding rules ordered by priority.

    Rules with ``line_keyword`` match individual EHF invoice lines before
    document-level supplier fallback rules, allowing split account/VAT/dimension
    coding across lines on the same EHF invoice. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await autopost_service.list_rules(db, company=context.company, active_only=bare_aktive)
    return [_rule_response(row) for row in rows]


@router.post(
    "/companies/{company_id}/autopost/regler",
    status_code=status.HTTP_201_CREATED,
    summary="Opprett leverandør- eller linjeregel for automatisk bokføring",
    openapi_extra=key_write(
        "opprette en leverandørregel for automatisk bokføring",
        always_approve=True,
    ),
)
async def create_autopost_rule(
    payload: CreateSupplierCodingRuleRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierCodingRuleResponse:
    """Create a deterministic supplier or EHF line-keyword coding rule for this company.

    Requires at least one matcher (``supplier_orgnr``, ``supplier_name_contains``,
    or ``line_keyword``) plus an active NS 4102 purchase/cost account and valid
    purchase VAT code. Refuses 422 ``invalid_autopost_rule`` on invalid inputs or
    404 ``dimension_not_found`` if ``dimension_value_id`` belongs to another company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    rule = await autopost_service.create_rule(
        db,
        company=context.company,
        user_id=user.id,
        priority=payload.priority,
        supplier_orgnr=payload.supplier_orgnr,
        supplier_name_contains=payload.supplier_name_contains,
        line_keyword=payload.line_keyword,
        account_number=payload.account_number,
        tax_code=payload.tax_code,
        dimension_value_id=payload.dimension_value_id,
        max_amount_nok=payload.max_amount_nok,
        active=payload.active,
    )
    return _rule_response(rule)


@router.patch(
    "/companies/{company_id}/autopost/regler/{rule_id}",
    summary="Oppdater en leverandørregel for automatisk bokføring",
    openapi_extra=key_write(
        "oppdatere en leverandørregel for automatisk bokføring",
        always_approve=True,
    ),
)
async def update_autopost_rule(
    rule_id: RuleIdPath,
    payload: UpdateSupplierCodingRuleRequest,
    context: CurrentCompany,
    db: DbSession,
) -> SupplierCodingRuleResponse:
    """Update a supplier or EHF line-keyword coding rule belonging to this company.

    404 ``autopost_rule_not_found`` when ``rule_id`` does not belong to this company.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    rule = await autopost_service.update_rule(
        db,
        company=context.company,
        rule_id=rule_id,
        priority=payload.priority,
        supplier_orgnr=payload.supplier_orgnr,
        supplier_orgnr_set="supplier_orgnr" in fields,
        supplier_name_contains=payload.supplier_name_contains,
        supplier_name_set="supplier_name_contains" in fields,
        line_keyword=payload.line_keyword,
        line_keyword_set="line_keyword" in fields,
        account_number=payload.account_number,
        tax_code=payload.tax_code,
        dimension_value_id=payload.dimension_value_id,
        dimension_value_set="dimension_value_id" in fields,
        max_amount_nok=payload.max_amount_nok,
        max_amount_set="max_amount_nok" in fields,
        active=payload.active,
    )
    return _rule_response(rule)


@router.delete(
    "/companies/{company_id}/autopost/regler/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Slett en leverandørregel for automatisk bokføring",
    openapi_extra=key_write(
        "slette en leverandørregel for automatisk bokføring",
        always_approve=True,
    ),
)
async def delete_autopost_rule(
    rule_id: RuleIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a supplier or EHF line-keyword coding rule belonging to this company.

    Existing audit entries retain their history with ``matched_rule_id`` set to null.
    404 ``autopost_rule_not_found`` if the rule does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await autopost_service.delete_rule(db, company=context.company, rule_id=rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


_PREVIEW_WINDOW_SECONDS = 60.0
_PREVIEW_MAX_PER_WINDOW = 20
_PREVIEW_MAX_KEYS = 2048
_preview_calls: dict[int, deque[float]] = {}


def _check_preview_throttle(company_id: int) -> None:
    now = time.monotonic()
    cutoff = now - _PREVIEW_WINDOW_SECONDS
    seen = _preview_calls.get(company_id)
    if seen is None:
        if len(_preview_calls) >= _PREVIEW_MAX_KEYS:
            stale = [cid for cid, q in _preview_calls.items() if not q or q[-1] <= cutoff]
            for cid in stale:
                _preview_calls.pop(cid, None)
            if len(_preview_calls) >= _PREVIEW_MAX_KEYS:
                _preview_calls.pop(next(iter(_preview_calls)), None)
        seen = deque()
        _preview_calls[company_id] = seen
    while seen and seen[0] <= cutoff:
        seen.popleft()
    if len(seen) >= _PREVIEW_MAX_PER_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "for mange forhåndsvisninger av automatisk bokføring det siste minuttet. Vent litt."
            ),
            headers={"Retry-After": "60"},
        )
    seen.append(now)


@router.get(
    "/companies/{company_id}/autopost/forhandsvis",
    summary="Forhåndsvis kontering og stoppgrunner for mottatte fakturaer",
    openapi_extra=KEY_READ,
)
async def preview_autopost(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    kilde: Annotated[
        AutopostSourceKind | None,
        Query(description="Valgfritt filter: `ehf` eller `epost`."),
    ] = None,
) -> AutopostPreviewResponse:
    """Preview proposed coding and concrete Norwegian hold reasons for all unbooked Mottatt items.

    Read-only and posts nothing. Always works even while ``enabled=false``, so
    bookkeepers can verify supplier rules, EHF line-level splits, period locks,
    duplicate checks, and Brønnøysundregistrene VAT registration checks before
    opting in. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    _check_preview_throttle(context.company.id)
    batch = await autopost_service.preview_incoming_batch(
        db,
        storage,
        company=context.company,
        source_kind=kilde,
        include_email=can_see_mottak_mail(request, context),
    )
    return AutopostPreviewResponse(
        company_id=context.company.id,
        settings_enabled=batch.settings_enabled,
        eligible_count=batch.eligible_count,
        held_count=batch.held_count,
        items=[AutopostPreviewItemResponse.model_validate(item) for item in batch.items],
    )


@router.post(
    "/companies/{company_id}/autopost/kjor",
    summary="Kjør automatisk bokføring av kvalifiserte mottatte fakturaer",
    openapi_extra=key_post("kjøre automatisk bokføring av mottatte fakturaer"),
)
async def run_autopost(
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: RunAutopostRequest | None = None,
) -> AutopostRunResponse:
    """Post all eligible unbooked EHF and email invoices and log every decision.

    Refuses with 409 ``autopost_disabled`` if the company has not opted in
    (``enabled=false``). Every eligible invoice is booked onto account 2400
    (Leverandørgjeld, journal ``KJOP``) with its PDF archived in the bilag
    archive, including multi-line EHF split coding across accounts/VAT/dimensions.
    Every held invoice remains unbooked in Mottatt with a concrete Norwegian
    explanation written to ``autopost_audit_entry``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    ehf_ids = payload.ehf_ids if payload is not None else None
    mail_ids = payload.mail_ids if payload is not None else None
    if ehf_ids is not None and mail_ids is None:
        mail_ids = []
    elif mail_ids is not None and ehf_ids is None:
        ehf_ids = []
    result = await autopost_service.run_autopost_batch(
        db,
        storage,
        company=context.company,
        user_id=user.id,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        source_kind=payload.source_kind if payload is not None else None,
        ehf_ids=ehf_ids,
        mail_ids=mail_ids,
        include_email=can_see_mottak_mail(request, context),
        commit=True,
    )
    for entry in result.entries:
        if entry.decision != AutopostDecision.BOKFORT.value:
            continue
        if entry.supplier_invoice_id is not None:
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=context.company.id,
                event_type="leverandorfaktura.bokfort",
                resource_type="supplier_invoice",
                resource_id=entry.supplier_invoice_id,
            )
        elif entry.transaction_pk is not None:
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=context.company.id,
                event_type="bilag.bokfort",
                resource_type="voucher",
                resource_id=entry.transaction_pk,
            )
    return AutopostRunResponse(
        company_id=context.company.id,
        booked_count=result.booked_count,
        held_count=result.held_count,
        failed_count=result.failed_count,
        entries=[_audit_response(entry) for entry in result.entries],
    )


@router.get(
    "/companies/{company_id}/autopost/logg",
    summary="Hent revisjonslogg for automatisk bokføring",
    openapi_extra=KEY_READ,
)
async def list_autopost_audit_log(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    beslutning: Annotated[
        AutopostDecision | None,
        Query(description="Filtrer på beslutning: `bokfort`, `holdt_tilbake` eller `feilet`."),
    ] = None,
    kilde: Annotated[
        AutopostSourceKind | None,
        Query(description="Filtrer på kilde: `ehf` eller `epost`."),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[AutopostAuditEntryResponse]:
    """Return the company's audit trail of every automatically booked, held, or failed invoice.

    Newest entries first. Each entry carries the decision, confidence score,
    coding source (``regel``, ``ki``, ``blandet``), concrete Norwegian explanation,
    and links to the resulting voucher/supplier invoice when booked. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await autopost_service.list_audit_entries(
        db,
        company=context.company,
        decision=beslutning,
        source_kind=kilde,
        include_email=can_see_mottak_mail(request, context),
        limit=limit,
        offset=offset,
    )
    return [_audit_response(row) for row in rows]
