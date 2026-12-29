"""Pydantic request and response schemas for third-party commerce connectors."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator

from myntos.api.v1.koblinger._auth_guards import MAX_PG_INT32
from myntos.api.v1.oppgjor import BookedOppgjorResponse, OppgjorVoucherLineResponse
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.domain.koblinger._sync_result import SyncResult
from myntos.domain.koblinger.adapters import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
)
from myntos.domain.koblinger.booking import CanonicalBookingPreview, ResolvedSaleLineInfo
from myntos.domain.koblinger.canonical import AuthMode, ConnectorCategory, EventKind
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.koblinger.service import BulkBookOutcome


def _reject_nul_text[T: str | None](value: T) -> T:
    if value is not None and "\x00" in value:
        raise ValueError("feltet inneholder ugyldige tegn")
    return value


class CatalogFieldOptionResponse(BaseModel):
    """One selectable option inside a dynamic connector form select field."""

    value: str
    label: str


class CatalogFieldResponse(BaseModel):
    """Dynamic input field definition rendered by the frontend connector setup dialog."""

    key: str
    label: str
    kind: Literal["text", "secret", "url", "select"]
    required: bool
    placeholder: str
    default: str | None
    help: str
    options: list[CatalogFieldOptionResponse]


class CatalogProviderResponse(BaseModel):
    """One registered third-party connector available to connect."""

    slug: str
    name: str
    category: ConnectorCategory
    monogram: str
    tagline: str
    description: str
    setup_steps: list[str]
    auth_modes: list[AuthMode]
    oauth_available: bool
    supports_polling: bool
    supports_webhooks: bool
    default_event_kind: EventKind
    credential_fields: list[CatalogFieldResponse]
    config_fields: list[CatalogFieldResponse]
    active_count: int


class ConnectorCatalogResponse(BaseModel):
    """Full list of registered third-party webshop, payment, and POS connectors."""

    company_id: int
    providers: list[CatalogProviderResponse]


class CommerceConnectionResponse(BaseModel):
    """Redacted view of one configured third-party connection (never exposes credentials)."""

    id: int
    company_id: int
    public_id: str
    provider: str
    provider_name: str
    category: ConnectorCategory
    monogram: str
    display_name: str
    status: str
    auth_mode: str
    supports_polling: bool
    supports_webhooks: bool
    webhook_url: str | None
    webhook_secret_prefix: str | None
    has_credentials: bool
    config: dict[str, Any]
    auto_post: bool
    sync_interval_minutes: int
    last_synced_at: datetime | None
    last_sync_status: str | None
    last_error_code: str | None
    last_error_message: str | None
    pending_events: int
    needs_review_events: int
    created_at: datetime
    updated_at: datetime


class CommerceConnectionListResponse(BaseModel):
    """All configured third-party connections for a company."""

    company_id: int
    connections: list[CommerceConnectionResponse]


class CreateConnectionRequest(BaseModel):
    """Request body to create a new third-party webshop, payment, or POS connection."""

    provider: str = Field(min_length=1, max_length=40)
    display_name: str | None = Field(default=None, max_length=120)
    auth_mode: AuthMode | None = None
    credentials: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    webhook_secret: str | None = Field(default=None, max_length=255)
    auto_post: bool = False
    sync_interval_minutes: int | None = Field(default=None, ge=0, le=1440)
    verify_connection: bool = False

    @field_validator("provider", "display_name", "webhook_secret")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul_text(value)


class CreateConnectionResponse(BaseModel):
    """Created connection plus one-time plaintext webhook secret (never shown again)."""

    connection: CommerceConnectionResponse
    webhook_secret: str | None = None
    test_result: ConnectionTestResponse | None = None


class UpdateConnectionRequest(BaseModel):
    """Partial update of connection settings, mapping defaults, or credentials."""

    display_name: str | None = Field(default=None, max_length=120)
    status: Literal["active", "paused"] | None = None
    credentials: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    webhook_secret: str | None = Field(default=None, max_length=255)
    auto_post: bool | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=0, le=1440)

    @field_validator("display_name", "webhook_secret")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul_text(value)


class RotateWebhookSecretResponse(BaseModel):
    """Newly rotated one-time webhook signing secret."""

    connection: CommerceConnectionResponse
    webhook_secret: str


class ConnectionTestResponse(BaseModel):
    """Result of testing connectivity against an external provider."""

    ok: bool
    message: str
    account_label: str | None = None


class SyncConnectionRequest(BaseModel):
    """Optional date window for on-demand syncing."""

    since: date | None = None
    until: date | None = None


class SyncConnectionResponse(BaseModel):
    """Counts returned after syncing a connection."""

    company_id: int
    connection_id: int
    fetched_count: int
    created_count: int
    duplicate_count: int
    auto_booked_count: int
    needs_review_count: int
    statement_ids: list[int] = Field(default_factory=list)
    skipped_unbooked_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class CommerceEventSummaryResponse(BaseModel):
    """One synced settlement or daily-sales event in the company's review queue."""

    id: int
    company_id: int
    connection_id: int
    provider: str
    provider_name: str
    event_kind: EventKind
    external_event_id: str
    event_date: date
    reference: str
    description: str
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    fees: Decimal
    net_amount: Decimal
    transaction_count: int
    status: str
    needs_review: bool
    warnings: list[str]
    booked_voucher_id: int | None
    booked_voucher_no: str | None
    booked_at: datetime | None
    auto_booked: bool
    error_message: str | None
    received_at: datetime


class CommerceEventListResponse(BaseModel):
    """List of synced commerce events with per-status counts."""

    company_id: int
    counts: dict[str, int]
    events: list[CommerceEventSummaryResponse]


class EventBookingOverridesRequest(BaseModel):
    """Optional VAT-code or account overrides when previewing or booking a synced event."""

    tax_code_overrides: dict[int, Annotated[str, Field(max_length=16)]] = Field(
        default_factory=dict, max_length=200
    )
    default_tax_code: str | None = Field(default=None, max_length=16)
    income_account: str | None = Field(default=None, max_length=16)
    payout_account: str | None = Field(default=None, max_length=16)
    fee_account: str | None = Field(default=None, max_length=16)
    use_clearing_account: bool | None = None
    description: str | None = Field(default=None, max_length=255)

    @field_validator(
        "default_tax_code",
        "income_account",
        "payout_account",
        "fee_account",
        "description",
    )
    @classmethod
    def _no_nul_fields(cls, value: str | None) -> str | None:
        return _reject_nul_text(value)

    @field_validator("tax_code_overrides")
    @classmethod
    def _no_nul_tax_overrides(cls, value: dict[int, str]) -> dict[int, str]:
        for code in value.values():
            _reject_nul_text(code)
        return value


class ResolvedSaleLineResponse(BaseModel):
    """Resolved VAT status for one canonical sales line in an event preview."""

    index: int
    description: str
    category: str
    gross_amount: Decimal
    vat_rate_pct: Decimal | None
    resolved_tax_code: str | None
    income_account: str | None
    needs_review: bool
    review_reason: str | None


class CanonicalBookingPreviewResponse(BaseModel):
    """Balanced voucher preview for one synced canonical commerce event."""

    company_id: int
    event_id: int
    provider: str
    event_kind: EventKind
    event_date: date
    reference: str
    description: str
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    fees: Decimal
    net_amount: Decimal
    needs_review: bool
    can_book: bool
    can_auto_book: bool
    sale_lines: list[ResolvedSaleLineResponse]
    lines: list[OppgjorVoucherLineResponse]
    total_debit: Decimal
    total_credit: Decimal
    warnings: list[str]
    blocking_reasons: list[str]
    will_create_accounts: list[str]


class BookAllEventsRequest(BaseModel):
    """Optional connection filter when bulk-booking clean ready events."""

    connection_id: int | None = Field(default=None, ge=1, le=MAX_PG_INT32)


class BulkBookEventsResponse(BaseModel):
    """Summary of bulk-booking ready synced commerce events."""

    company_id: int
    booked_count: int
    skipped_count: int
    booked_voucher_nos: list[str]
    skipped_event_ids: list[int]
    errors: list[str]


class OAuthStartRequest(BaseModel):
    """Request body to start a provider OAuth 2.0 connection flow."""

    display_name: str | None = Field(default=None, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("display_name")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul_text(value)


class OAuthStartResponse(BaseModel):
    """Authorization URL to redirect the browser to for OAuth 2.0 approval."""

    authorize_url: str


# --- Response mappers ---------------------------------------------------------


def field_spec_response(spec: ConnectorFieldSpec, *, is_en: bool) -> CatalogFieldResponse:
    return CatalogFieldResponse(
        key=spec.key,
        label=spec.label_en if is_en else spec.label_nb,
        kind=spec.kind,
        required=spec.required,
        placeholder=spec.placeholder,
        default=spec.default,
        help=spec.help_en if is_en else spec.help_nb,
        options=[
            CatalogFieldOptionResponse(
                value=opt.value,
                label=opt.label_en if is_en else opt.label_nb,
            )
            for opt in spec.options
        ],
    )


def catalog_provider_response(
    adapter: BaseConnectorAdapter,
    *,
    is_en: bool,
    oauth_available: bool,
    active_count: int,
) -> CatalogProviderResponse:
    m = adapter.manifest
    return CatalogProviderResponse(
        slug=m.slug,
        name=m.name,
        category=m.category,
        monogram=m.monogram,
        tagline=m.tagline_en if is_en else m.tagline_nb,
        description=m.description_en if is_en else m.description_nb,
        setup_steps=list(m.setup_steps_en if is_en else m.setup_steps_nb),
        auth_modes=list(m.auth_modes),
        oauth_available=oauth_available,
        supports_polling=m.supports_polling,
        supports_webhooks=m.supports_webhooks,
        default_event_kind=m.default_event_kind,
        credential_fields=[field_spec_response(f, is_en=is_en) for f in m.credential_fields],
        config_fields=[field_spec_response(f, is_en=is_en) for f in m.config_fields],
        active_count=active_count,
    )


def connection_response(
    conn: CommerceConnection,
    adapter: BaseConnectorAdapter,
    *,
    public_api_url: str,
    pending_events: int = 0,
    needs_review_events: int = 0,
) -> CommerceConnectionResponse:
    m = adapter.manifest
    webhook_url = (
        f"{public_api_url.rstrip('/')}/api/v1/webhooks/koblinger/{conn.public_id}"
        if m.supports_webhooks
        else None
    )
    return CommerceConnectionResponse(
        id=conn.id,
        company_id=conn.company_id,
        public_id=conn.public_id,
        provider=conn.provider,
        provider_name=m.name,
        category=m.category,
        monogram=m.monogram,
        display_name=conn.display_name,
        status=conn.status,
        auth_mode=conn.auth_mode,
        supports_polling=m.supports_polling,
        supports_webhooks=m.supports_webhooks,
        webhook_url=webhook_url,
        webhook_secret_prefix=conn.webhook_secret_prefix,
        has_credentials=bool(conn.credentials_encrypted),
        config=dict(conn.config_json or {}),
        auto_post=bool(conn.auto_post),
        sync_interval_minutes=conn.sync_interval_minutes,
        last_synced_at=conn.last_synced_at,
        last_sync_status=conn.last_sync_status,
        last_error_code=conn.last_error_code,
        last_error_message=localize_text(conn.last_error_message)
        if conn.last_error_message
        else None,
        pending_events=pending_events,
        needs_review_events=needs_review_events,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
    )


def test_result_response(result: ConnectionTestResult, *, is_en: bool) -> ConnectionTestResponse:
    return ConnectionTestResponse(
        ok=result.ok,
        message=result.message_en if is_en else result.message_nb,
        account_label=result.account_label,
    )


def sync_response(
    company_id: int, connection_id: int, result: SyncResult
) -> SyncConnectionResponse:
    return SyncConnectionResponse(
        company_id=company_id,
        connection_id=connection_id,
        fetched_count=result.fetched_count,
        created_count=result.created_count,
        duplicate_count=result.duplicate_count,
        auto_booked_count=result.auto_booked_count,
        needs_review_count=result.needs_review_count,
        statement_ids=list(result.statement_ids),
        skipped_unbooked_count=result.skipped_unbooked_count,
        warnings=localize_list(list(result.warnings)),
    )


def event_summary_response(
    ev: CommerceEvent, *, provider_name: str
) -> CommerceEventSummaryResponse:
    return CommerceEventSummaryResponse(
        id=ev.id,
        company_id=ev.company_id,
        connection_id=ev.connection_id,
        provider=ev.provider,
        provider_name=provider_name,
        event_kind=EventKind(ev.event_kind),
        external_event_id=ev.external_event_id,
        event_date=ev.event_date,
        reference=ev.reference,
        description=ev.description,
        currency=ev.currency,
        gross_sales=ev.gross_sales,
        refunds=ev.refunds,
        fees=ev.fees,
        net_amount=ev.net_amount,
        transaction_count=ev.transaction_count,
        status=ev.status,
        needs_review=bool(ev.needs_review),
        warnings=localize_list(ev.warnings_json or []),
        booked_voucher_id=ev.booked_voucher_id,
        booked_voucher_no=ev.booked_voucher_no,
        booked_at=ev.booked_at,
        auto_booked=bool(ev.auto_booked),
        error_message=localize_text(ev.error_message) if ev.error_message else None,
        received_at=ev.received_at,
    )


def _sale_line_resp(info: ResolvedSaleLineInfo) -> ResolvedSaleLineResponse:
    return ResolvedSaleLineResponse(
        index=info.index,
        description=info.description,
        category=info.category,
        gross_amount=info.gross_amount,
        vat_rate_pct=info.vat_rate_pct,
        resolved_tax_code=info.resolved_tax_code,
        income_account=info.income_account,
        needs_review=info.needs_review,
        review_reason=localize_text(info.review_reason) if info.review_reason else None,
    )


def preview_response(
    company_id: int, preview: CanonicalBookingPreview
) -> CanonicalBookingPreviewResponse:
    return CanonicalBookingPreviewResponse(
        company_id=company_id,
        event_id=preview.event_id,
        provider=preview.provider,
        event_kind=preview.event_kind,
        event_date=preview.event_date,
        reference=preview.reference,
        description=preview.description,
        currency=preview.currency,
        gross_sales=preview.gross_sales,
        refunds=preview.refunds,
        fees=preview.fees,
        net_amount=preview.net_amount,
        needs_review=preview.needs_review,
        can_book=preview.can_book,
        can_auto_book=preview.can_auto_book,
        sale_lines=[_sale_line_resp(line) for line in preview.sale_lines],
        lines=[
            OppgjorVoucherLineResponse(
                account_number=line.account_number,
                account_description=line.account_description,
                description=line.description,
                debit=line.debit,
                credit=line.credit,
                tax_code=line.tax_code,
                tax_rate=line.tax_rate,
                tax_base=line.tax_base,
                debit_tax_amount=line.debit_tax_amount,
                credit_tax_amount=line.credit_tax_amount,
            )
            for line in preview.lines
        ],
        total_debit=preview.total_debit,
        total_credit=preview.total_credit,
        warnings=localize_list(preview.warnings),
        blocking_reasons=localize_list(preview.blocking_reasons),
        will_create_accounts=list(preview.will_create_accounts),
    )


def _localize_bulk_error(entry: str) -> str:
    prefix, sep, detail = entry.partition(": ")
    if not sep:
        return localize_text(entry)
    return f"{prefix}: {localize_text(detail)}"


def bulk_book_response(company_id: int, outcome: BulkBookOutcome) -> BulkBookEventsResponse:
    return BulkBookEventsResponse(
        company_id=company_id,
        booked_count=outcome.booked_count,
        skipped_count=outcome.skipped_count,
        booked_voucher_nos=list(outcome.booked_voucher_nos),
        skipped_event_ids=list(outcome.skipped_event_ids),
        errors=[_localize_bulk_error(entry) for entry in outcome.errors],
    )


__all__ = [
    "BookAllEventsRequest",
    "BookedOppgjorResponse",
    "BulkBookEventsResponse",
    "CanonicalBookingPreviewResponse",
    "CommerceConnectionListResponse",
    "CommerceConnectionResponse",
    "CommerceEventListResponse",
    "CommerceEventSummaryResponse",
    "ConnectionTestResponse",
    "ConnectorCatalogResponse",
    "CreateConnectionRequest",
    "CreateConnectionResponse",
    "EventBookingOverridesRequest",
    "OAuthStartRequest",
    "OAuthStartResponse",
    "RotateWebhookSecretResponse",
    "SyncConnectionRequest",
    "SyncConnectionResponse",
    "UpdateConnectionRequest",
    "bulk_book_response",
    "catalog_provider_response",
    "connection_response",
    "event_summary_response",
    "preview_response",
    "sync_response",
    "test_result_response",
]
