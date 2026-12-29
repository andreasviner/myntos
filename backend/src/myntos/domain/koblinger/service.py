"""Company-scoped CRUD for third-party commerce connections and synced events.

Every query filters explicitly on ``company.id`` (docs/company-isolation.md).
Credentials are stored as AES-256-GCM encrypted JSON via ``EncryptedText`` and
never serialized back to API callers.
"""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.field_crypto import is_field_encryption_configured
from myntos.domain.identity.models import User
from myntos.domain.koblinger.adapters import BaseConnectorAdapter, get_adapter
from myntos.domain.koblinger.adapters.base import (
    ALLOWED_ACCOUNTING_CONFIG_KEYS,
    CREDENTIAL_BOUND_CONFIG_KEYS,
    norm_endpoint_value,
)
from myntos.domain.koblinger.booking import BookingOverrides, book_commerce_event
from myntos.domain.koblinger.canonical import (
    ALLOWED_COMMERCE_TAX_CODES,
    AuthMode,
)
from myntos.domain.koblinger.errors import (
    GENERIC_BOOKING_ERROR as _GENERIC_BOOKING_ERROR,
)
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorEncryptionUnavailableError,
    ConnectorEventAlreadyBookedError,
    ConnectorEventNotFoundError,
    ConnectorLimitReachedError,
    InvalidConnectorConfigError,
)
from myntos.domain.koblinger.errors import (
    is_safe_domain_error as _is_safe_domain_error,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.oppgjor.common import BookedOppgjorVoucher

MAX_CONNECTIONS_PER_COMPANY = 25
MAX_DISPLAY_NAME_LENGTH = 120
MIN_WEBHOOK_SECRET_LENGTH = 16
WEBHOOK_SECRET_PREFIX = "myntos_whk_"  # noqa: S105 - public format prefix, not a credential
MIN_POLL_INTERVAL_MINUTES = 60
MAX_POLL_INTERVAL_MINUTES = 1440
_MAX_PG_INT32 = 2_147_483_647


def _is_valid_pg_int32(value: int) -> bool:
    return not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


logger = logging.getLogger(__name__)


def _format_webhook_secret_prefix(secret: str) -> str:
    """Return a non-sensitive display prefix for a stored webhook signing secret."""
    if secret.startswith(WEBHOOK_SECRET_PREFIX):
        return secret[: len(WEBHOOK_SECRET_PREFIX) + 3]
    if secret.startswith("whsec_"):
        return secret[: len("whsec_") + 4]
    if len(secret) >= 20:
        return f"{secret[:4]}…"
    return "***"


_ALLOWED_ACCOUNTING_CONFIG_KEYS = ALLOWED_ACCOUNTING_CONFIG_KEYS
_CREDENTIAL_BOUND_CONFIG_KEYS = CREDENTIAL_BOUND_CONFIG_KEYS
_norm_endpoint_value = norm_endpoint_value


@dataclass(frozen=True)
class CreatedConnectionResult:
    """Newly created connection plus one-time plaintext webhook signing secret (if any)."""

    connection: CommerceConnection
    webhook_secret: str | None


@dataclass(frozen=True)
class BulkBookOutcome:
    """Per-event result returned by ``POST .../hendelser/bokfor-alle``."""

    booked_count: int
    skipped_count: int
    booked_voucher_nos: tuple[str, ...]
    skipped_event_ids: tuple[int, ...]
    errors: tuple[str, ...]


def generate_webhook_secret() -> str:
    """Generate a 256-bit URL-safe webhook signing secret."""
    from myntos.domain.webhooks.crypto import generate_signing_secret

    return generate_signing_secret(prefix=WEBHOOK_SECRET_PREFIX)


def _require_secret_encryption_in_production() -> None:
    """Fail closed in production rather than persisting third-party secrets in plaintext."""
    settings = get_settings()
    if settings.environment == "production" and not is_field_encryption_configured(settings):
        raise ConnectorEncryptionUnavailableError(
            "krypteringsnøkkel for lagring av tredjepartsnøkler er ikke konfigurert i produksjon"
        )


def parse_stored_credentials(connection: CommerceConnection) -> dict[str, Any]:
    """Decode decrypted credentials JSON from a ``CommerceConnection`` row."""
    raw = connection.credentials_encrypted
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


async def assert_connection_capacity(db: AsyncSession, company: Company) -> None:
    """Verify the company has room for another third-party connector before external I/O."""
    existing_count = int(
        await db.scalar(
            select(func.count(CommerceConnection.id)).where(
                CommerceConnection.company_id == company.id
            )
        )
        or 0
    )
    if existing_count >= MAX_CONNECTIONS_PER_COMPANY:
        raise ConnectorLimitReachedError(
            f"selskapet har nådd grensen på {MAX_CONNECTIONS_PER_COMPANY} tredjepartstilkoblinger"
        )


def _validate_custom_webhook_secret(secret: str) -> str:
    cleaned = secret.strip()
    if _has_control_chars(cleaned):
        raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")
    if len(cleaned) < MIN_WEBHOOK_SECRET_LENGTH:
        raise InvalidConnectorConfigError(
            f"egen webhook-hemmelighet må være minst {MIN_WEBHOOK_SECRET_LENGTH} tegn"
        )
    return cleaned


def _clean_display_name(raw: str | None, *, fallback: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return fallback[:MAX_DISPLAY_NAME_LENGTH]
    if _has_control_chars(cleaned):
        raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")
    if len(cleaned) > MAX_DISPLAY_NAME_LENGTH:
        raise InvalidConnectorConfigError(f"navnet kan være høyst {MAX_DISPLAY_NAME_LENGTH} tegn")
    return cleaned


def _clean_sync_interval(value: int | None, *, supports_polling: bool) -> int:
    if not supports_polling:
        return 0
    if value is None:
        return 360
    if value == 0:
        return 0
    if value < MIN_POLL_INTERVAL_MINUTES or value > MAX_POLL_INTERVAL_MINUTES:
        raise InvalidConnectorConfigError(
            f"synkroniseringsintervall må være 0 (kun manuelt/webhook) eller mellom "
            f"{MIN_POLL_INTERVAL_MINUTES} og {MAX_POLL_INTERVAL_MINUTES} minutter"
        )
    return value


def _validate_accounting_config(config: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(config)
    tax_code = str(cleaned.get("default_tax_code") or "").strip()
    if tax_code:
        if tax_code not in ALLOWED_COMMERCE_TAX_CODES:
            allowed = ", ".join(sorted(ALLOWED_COMMERCE_TAX_CODES))
            raise InvalidConnectorConfigError(
                f"ugyldig standard mva-kode {tax_code!r}. Gyldige koder er: {allowed}"
            )
        cleaned["default_tax_code"] = tax_code
    else:
        cleaned.pop("default_tax_code", None)

    for acc_key in ("default_income_account", "default_payout_account", "default_fee_account"):
        raw_acc = str(cleaned.get(acc_key) or "").strip()
        if raw_acc:
            if not (raw_acc.isascii() and raw_acc.isdigit() and len(raw_acc) == 4):
                raise InvalidConnectorConfigError(
                    f"kontonummeret {raw_acc!r} må bestå av fire sifre"
                )
            cleaned[acc_key] = raw_acc
        else:
            cleaned.pop(acc_key, None)

    if "use_clearing_account" in cleaned:
        cleaned["use_clearing_account"] = bool(cleaned["use_clearing_account"])
    return cleaned


async def list_connections(
    db: AsyncSession, company: Company
) -> list[tuple[CommerceConnection, int, int]]:
    """Return all connections for ``company`` with ``(pending_count, needs_review_count)``."""
    connections = list(
        await db.scalars(
            select(CommerceConnection)
            .where(CommerceConnection.company_id == company.id)
            .order_by(CommerceConnection.created_at.desc(), CommerceConnection.id.desc())
        )
    )
    if not connections:
        return []

    counts_rows = (
        await db.execute(
            select(
                CommerceEvent.connection_id,
                CommerceEvent.status,
                func.count(CommerceEvent.id),
            )
            .where(
                CommerceEvent.company_id == company.id,
                CommerceEvent.status.in_(("pending", "needs_review")),
            )
            .group_by(CommerceEvent.connection_id, CommerceEvent.status)
        )
    ).all()
    counts_map: dict[tuple[int, str], int] = {
        (int(cid), str(st)): int(cnt) for cid, st, cnt in counts_rows
    }
    return [
        (
            conn,
            counts_map.get((conn.id, "pending"), 0),
            counts_map.get((conn.id, "needs_review"), 0),
        )
        for conn in connections
    ]


async def get_connection(
    db: AsyncSession, company: Company, connection_id: int, *, for_update: bool = False
) -> CommerceConnection:
    """Fetch one connection strictly scoped to ``company`` or raise 404."""
    if not _is_valid_pg_int32(connection_id):
        raise ConnectionNotFoundError("fant ikke tilkoblingen for dette selskapet")
    stmt = select(CommerceConnection).where(
        CommerceConnection.id == connection_id,
        CommerceConnection.company_id == company.id,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    conn = await db.scalar(stmt)
    if conn is None:
        raise ConnectionNotFoundError("fant ikke tilkoblingen for dette selskapet")
    return conn


async def create_connection(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    provider: str,
    display_name: str | None = None,
    auth_mode: AuthMode | None = None,
    credentials: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    webhook_secret: str | None = None,
    auto_post: bool = False,
    sync_interval_minutes: int | None = None,
    status: str = "active",
) -> CreatedConnectionResult:
    """Validate and persist a new third-party commerce connection."""
    adapter: BaseConnectorAdapter = get_adapter(provider)
    # Lock Company FOR NO KEY UPDATE before counting connections so concurrent
    # create requests cannot bypass MAX_CONNECTIONS_PER_COMPANY.
    await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    await assert_connection_capacity(db, company)

    effective_auth = auth_mode or adapter.manifest.auth_modes[0]
    clean_creds, clean_cfg = adapter.validate_inputs(
        auth_mode=effective_auth,
        credentials=credentials or {},
        config=config or {},
    )
    clean_cfg = _validate_accounting_config(clean_cfg)
    interval = _clean_sync_interval(
        sync_interval_minutes, supports_polling=adapter.manifest.supports_polling
    )

    generated_or_custom_secret: str | None = None
    secret_prefix: str | None = None
    if adapter.manifest.supports_webhooks:
        provided = (webhook_secret or "").strip()
        generated_or_custom_secret = (
            _validate_custom_webhook_secret(provided) if provided else generate_webhook_secret()
        )
        secret_prefix = _format_webhook_secret_prefix(generated_or_custom_secret)

    if clean_creds or generated_or_custom_secret:
        _require_secret_encryption_in_production()

    conn = CommerceConnection(
        company_id=company.id,
        public_id=secrets.token_urlsafe(24),
        provider=adapter.manifest.slug,
        display_name=_clean_display_name(display_name, fallback=adapter.manifest.name),
        status=status,
        auth_mode=effective_auth.value,
        credentials_encrypted=json.dumps(clean_creds) if clean_creds else None,
        webhook_secret_encrypted=generated_or_custom_secret,
        webhook_secret_prefix=secret_prefix,
        config_json=clean_cfg,
        auto_post=bool(auto_post),
        sync_interval_minutes=interval,
        created_by_user_id=user.id,
    )
    db.add(conn)
    await db.flush()
    return CreatedConnectionResult(
        connection=conn,
        webhook_secret=generated_or_custom_secret,
    )


async def update_connection(
    db: AsyncSession,
    *,
    company: Company,
    connection_id: int,
    display_name: str | None = None,
    status: str | None = None,
    credentials: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    webhook_secret: str | None = None,
    auto_post: bool | None = None,
    sync_interval_minutes: int | None = None,
) -> CommerceConnection:
    """Partially update an existing connection without erasing omitted secrets."""
    conn = await get_connection(db, company, connection_id, for_update=True)
    adapter = get_adapter(conn.provider)

    if display_name is not None:
        conn.display_name = _clean_display_name(display_name, fallback=adapter.manifest.name)

    if status is not None:
        if status not in {"active", "paused"}:
            raise InvalidConnectorConfigError("status må være «active» eller «paused»")
        conn.status = status
        if status == "active":
            conn.last_error_code = None
            conn.last_error_message = None

    existing_creds = parse_stored_credentials(conn)
    incoming_creds: dict[str, str] = {}
    if credentials is not None:
        for key, val in credentials.items():
            if val is not None and str(val).strip():
                incoming_creds[str(key)] = str(val).strip()

    old_cfg = dict(conn.config_json or {})
    merged_cfg = dict(old_cfg)
    if config is not None:
        for key, val in config.items():
            if val is None or (isinstance(val, str) and not val.strip()):
                if key in _ALLOWED_ACCOUNTING_CONFIG_KEYS or not any(
                    spec.key == key and spec.required for spec in adapter.manifest.config_fields
                ):
                    merged_cfg.pop(key, None)
            else:
                merged_cfg[key] = val

    endpoint_keys = _CREDENTIAL_BOUND_CONFIG_KEYS | {
        spec.key for spec in adapter.manifest.config_fields if spec.kind == "url"
    }
    # Normalize config first (pure validation, no I/O) to compare canonical host/URL
    # values without false positives on trailing slashes or casing differences.
    probe_creds = dict(existing_creds)
    probe_creds.update(incoming_creds)
    _, normalized_cfg = adapter.validate_inputs(
        auth_mode=AuthMode(conn.auth_mode),
        credentials=probe_creds,
        config=merged_cfg,
    )
    endpoint_changed = any(
        _norm_endpoint_value(old_cfg.get(k)) != _norm_endpoint_value(normalized_cfg.get(k))
        for k in endpoint_keys
        if k in old_cfg or k in normalized_cfg
    )

    if endpoint_changed:
        # Never carry saved API keys or OAuth tokens over to a new host/shop/environment.
        merged_creds: dict[str, Any] = dict(incoming_creds)
        if conn.auth_mode == AuthMode.API_KEY.value:
            missing_required = [
                spec.key
                for spec in adapter.manifest.credential_fields
                if spec.required and not merged_creds.get(spec.key)
            ]
            if missing_required:
                raise InvalidConnectorConfigError(
                    "når du endrer adresse eller miljø for tilkoblingen, "
                    "må du legge inn nye tilgangsnøkler samtidig"
                )
        elif conn.auth_mode == AuthMode.OAUTH2.value and not merged_creds:
            conn.status = "pending_oauth"
        conn.sync_cursor = None
    else:
        merged_creds = dict(existing_creds)
        merged_creds.update(incoming_creds)
        cursor_reset_keys = {
            spec.key for spec in adapter.manifest.config_fields if spec.resets_sync_cursor
        }
        if any(
            _norm_endpoint_value(old_cfg.get(k)) != _norm_endpoint_value(normalized_cfg.get(k))
            for k in cursor_reset_keys
        ):
            # Switching or clearing a feed-scope filter should re-pull the initial window
            # for newly included accounts/units instead of resuming from the old cursor.
            conn.sync_cursor = None

    clean_creds, clean_cfg = adapter.validate_inputs(
        auth_mode=AuthMode(conn.auth_mode),
        credentials=merged_creds,
        config=merged_cfg,
    )
    clean_cfg = _validate_accounting_config(clean_cfg)
    if (
        status == "active"
        and conn.auth_mode in {AuthMode.API_KEY.value, AuthMode.OAUTH2.value}
        and not clean_creds
    ):
        raise InvalidConnectorConfigError(
            "tilkoblingen mangler lagrede tilgangsnøkler. "
            "Legg inn nøkler på nytt under Tilkoblinger"
        )
    creds_modified = endpoint_changed or bool(incoming_creds)
    if (creds_modified and clean_creds) or (
        webhook_secret is not None and webhook_secret.strip() and adapter.manifest.supports_webhooks
    ):
        _require_secret_encryption_in_production()

    if creds_modified:
        conn.credentials_encrypted = json.dumps(clean_creds) if clean_creds else None
    conn.config_json = clean_cfg

    if webhook_secret is not None and webhook_secret.strip() and adapter.manifest.supports_webhooks:
        cleaned_wh = _validate_custom_webhook_secret(webhook_secret)
        conn.webhook_secret_encrypted = cleaned_wh
        conn.webhook_secret_prefix = _format_webhook_secret_prefix(cleaned_wh)

    if auto_post is not None:
        conn.auto_post = bool(auto_post)

    if sync_interval_minutes is not None:
        conn.sync_interval_minutes = _clean_sync_interval(
            sync_interval_minutes, supports_polling=adapter.manifest.supports_polling
        )

    conn.updated_at = utc_now()
    await db.flush()
    return conn


async def rotate_webhook_secret(
    db: AsyncSession, *, company: Company, connection_id: int
) -> tuple[CommerceConnection, str]:
    """Rotate a connection's webhook signing secret and return the new secret once."""
    conn = await get_connection(db, company, connection_id, for_update=True)
    adapter = get_adapter(conn.provider)
    if not adapter.manifest.supports_webhooks:
        raise InvalidConnectorConfigError(f"{adapter.manifest.name} bruker ikke webhooks")
    _require_secret_encryption_in_production()
    new_secret = generate_webhook_secret()
    conn.webhook_secret_encrypted = new_secret
    conn.webhook_secret_prefix = _format_webhook_secret_prefix(new_secret)
    conn.updated_at = utc_now()
    await db.flush()
    return conn, new_secret


async def delete_connection(db: AsyncSession, *, company: Company, connection_id: int) -> None:
    """Disconnect and delete a commerce connection (posted vouchers stay immutable)."""
    conn = await get_connection(db, company, connection_id, for_update=True)
    await db.delete(conn)
    await db.flush()


async def list_events(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: str | None = None,
    connection_id: int | None = None,
    provider: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 100,
) -> tuple[list[CommerceEvent], dict[str, int]]:
    """List synced canonical events for ``company`` plus per-status summary counts."""
    count_rows = (
        await db.execute(
            select(CommerceEvent.status, func.count(CommerceEvent.id))
            .where(CommerceEvent.company_id == company.id)
            .group_by(CommerceEvent.status)
        )
    ).all()
    counts = {"pending": 0, "needs_review": 0, "booked": 0, "ignored": 0, "error": 0}
    for st, cnt in count_rows:
        counts[str(st)] = int(cnt)

    if (
        (connection_id is not None and not _is_valid_pg_int32(connection_id))
        or (status_filter is not None and "\x00" in status_filter)
        or (provider is not None and "\x00" in provider)
    ):
        return [], counts

    stmt = select(CommerceEvent).where(CommerceEvent.company_id == company.id)
    if status_filter == "open":
        stmt = stmt.where(CommerceEvent.status.in_(("pending", "needs_review", "error")))
    elif status_filter and status_filter != "all":
        stmt = stmt.where(CommerceEvent.status == status_filter)
    if connection_id is not None:
        stmt = stmt.where(CommerceEvent.connection_id == connection_id)
    if provider:
        stmt = stmt.where(CommerceEvent.provider == provider.strip().lower())
    if from_date is not None:
        stmt = stmt.where(CommerceEvent.event_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(CommerceEvent.event_date <= to_date)

    stmt = stmt.order_by(CommerceEvent.event_date.desc(), CommerceEvent.id.desc()).limit(
        max(1, min(limit, 500))
    )
    events = list(await db.scalars(stmt))
    return events, counts


async def get_event(
    db: AsyncSession, *, company: Company, event_id: int, for_update: bool = False
) -> tuple[CommerceEvent, CommerceConnection]:
    """Load one synced event and its owning connection strictly scoped to ``company``."""
    if not _is_valid_pg_int32(event_id):
        raise ConnectorEventNotFoundError("fant ikke synkronisert oppgjør for dette selskapet")
    stmt = select(CommerceEvent).where(
        CommerceEvent.id == event_id,
        CommerceEvent.company_id == company.id,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    event = await db.scalar(stmt)
    if event is None:
        raise ConnectorEventNotFoundError("fant ikke synkronisert oppgjør for dette selskapet")
    conn = await get_connection(db, company, event.connection_id)
    return event, conn


async def _guard_not_actively_booked(
    db: AsyncSession,
    *,
    company: Company,
    event: CommerceEvent,
    error_message: str,
) -> None:
    """Refuse mutating an event that is booked or points to an unreversed voucher.

    If the linked voucher was reversed via audit-trail reversal, clears the
    stale voucher link so the event can be ignored or restored safely.
    """
    if event.status != "booked" and event.booked_voucher_id is None:
        return
    if event.booked_voucher_id is None:
        raise ConnectorEventAlreadyBookedError(error_message)
    reversal_pk = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk == event.booked_voucher_id,
        )
        .limit(1)
    )
    if reversal_pk is None:
        raise ConnectorEventAlreadyBookedError(error_message)
    event.booked_voucher_id = None
    event.booked_voucher_no = None
    event.booked_at = None
    event.booked_by_user_id = None


async def ignore_event(db: AsyncSession, *, company: Company, event_id: int) -> CommerceEvent:
    """Mark an unbooked synced event as ignored (for example already imported via CSV)."""
    event, _ = await get_event(db, company=company, event_id=event_id, for_update=True)
    await _guard_not_actively_booked(
        db,
        company=company,
        event=event,
        error_message=(
            "et allerede bokført oppgjør kan ikke ignoreres (reverser bilaget i stedet)"
        ),
    )
    event.status = "ignored"
    await db.flush()
    return event


async def restore_event(db: AsyncSession, *, company: Company, event_id: int) -> CommerceEvent:
    """Restore an ignored synced event back into the review queue."""
    event, _ = await get_event(db, company=company, event_id=event_id, for_update=True)
    await _guard_not_actively_booked(
        db,
        company=company,
        event=event,
        error_message="oppgjøret er allerede bokført",
    )
    event.status = "needs_review" if event.needs_review else "pending"
    await db.flush()
    return event


async def book_all_ready_events(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    connection_id: int | None = None,
    agent_key_id: int | None = None,
) -> BulkBookOutcome:
    """Book every clean ``pending`` event for ``company``, skipping ``needs_review`` items."""
    if connection_id is not None and not _is_valid_pg_int32(connection_id):
        return BulkBookOutcome(0, 0, (), (), ())
    stmt = (
        select(CommerceEvent)
        .where(
            CommerceEvent.company_id == company.id,
            CommerceEvent.status == "pending",
            CommerceEvent.needs_review.is_(False),
        )
        .order_by(CommerceEvent.event_date.asc(), CommerceEvent.id.asc())
        .limit(100)
    )
    if connection_id is not None:
        stmt = stmt.where(CommerceEvent.connection_id == connection_id)

    rows = list(await db.scalars(stmt))
    # Pre-lock all candidate CommerceEvent rows in ascending ID order BEFORE
    # any Journal(BILAG) lock is taken by book_commerce_event, eliminating
    # AB-BA deadlocks across multi-event loops and concurrent single bookings.
    candidate_ids = sorted(ev.id for ev in rows)
    if candidate_ids:
        locked_rows = list(
            await db.scalars(
                select(CommerceEvent)
                .where(
                    CommerceEvent.company_id == company.id,
                    CommerceEvent.id.in_(candidate_ids),
                )
                .order_by(CommerceEvent.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        locked_by_id = {ev.id: ev for ev in locked_rows}
        rows = [
            locked_by_id[ev.id]
            for ev in rows
            if ev.id in locked_by_id
            and locked_by_id[ev.id].status == "pending"
            and not locked_by_id[ev.id].needs_review
        ]

    booked_nos: list[str] = []
    skipped_ids: list[int] = []
    errors: list[str] = []
    conn_cache: dict[int, CommerceConnection] = {}

    for ev in rows:
        conn = conn_cache.get(ev.connection_id)
        if conn is None:
            conn = await get_connection(db, company, ev.connection_id)
            conn_cache[ev.connection_id] = conn
        try:
            async with db.begin_nested():
                booked: BookedOppgjorVoucher = await book_commerce_event(
                    db,
                    company=company,
                    connection=conn,
                    event_row=ev,
                    user=user,
                    overrides=BookingOverrides(),
                    agent_key_id=agent_key_id,
                    auto_booked=False,
                )
            booked_nos.append(booked.voucher_no)
        except Exception as err:
            skipped_ids.append(ev.id)
            if _is_safe_domain_error(err):
                logger.warning(
                    "Bulk booking skipped for commerce event %s (%s)",
                    ev.id,
                    type(err).__name__,
                )
                safe_err = str(err)
            else:
                logger.exception("Unexpected error bulk-booking commerce event %s", ev.id)
                safe_err = _GENERIC_BOOKING_ERROR
            errors.append(f"{ev.reference or ev.external_event_id}: {safe_err}")

    return BulkBookOutcome(
        booked_count=len(booked_nos),
        skipped_count=len(skipped_ids),
        booked_voucher_nos=tuple(booked_nos),
        skipped_event_ids=tuple(skipped_ids),
        errors=tuple(errors[:20]),
    )
