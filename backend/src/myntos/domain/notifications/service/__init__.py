"""Push notification device registration, preferences, event dispatch, and sweeps.

Service functions that belong to HTTP requests flush and let the request
lifecycle commit, matching the rest of Myntos. Background triggers and the
periodic deadline sweep open their own short sessions and commit per step so a
single push failure never rolls back accounting writes.
"""

from __future__ import annotations

from myntos.core.config import get_settings

# Do not import ``..mva_threshold`` at package import time: ``mva_threshold``
# depends on ``service.{_common,dispatch,events}``, so re-exporting it here
# creates a circular import whenever a router (e.g. ``api.v1.cashflow`` loaded
# via plugins before ``notifications.service``) imports ``mva_threshold`` first.
from ._common import (
    _ACTIVE_CONSENT_STATUSES,
    _DELIVERY_LOG_RETENTION_DAYS,
    _EXPO_TOKEN_RE,
    _FIRST_SWEEP_DELAY_SECONDS,
    _INSTALLATION_ID_RE,
    _NATIVE_TOKEN_RE,
    _PENDING_PUSH_TASKS,
    _UTC,
    PreferencesSnapshot,
    SweepSummary,
    TestPushResult,
    _category_enabled,
    _Recipient,
    _role_has_ledger_read,
    logger,
    parse_deadline_stages,
    parse_supplier_due_hours,
    parse_unpaid_invoice_stages,
    serialize_deadline_stages,
    serialize_supplier_due_hours,
    serialize_unpaid_invoice_stages,
)
from .dispatch import (
    _claim_dedupe_key,
    _eligible_company_recipients,
    dispatch_to_recipient,
    prune_old_delivery_logs,
    send_test_notification,
)
from .events import (
    _agent_approval_payload,
    _attestering_payload,
    _company_has_active_device,
    _incoming_invoice_payload,
    _resolve_sessions,
    _unpaid_invoice_payload,
    _unplanned_bill_payload,
    _user_has_active_device,
    dispatch_agent_approval_task,
    notify_agent_approval,
    notify_agent_approval_bg,
    notify_attestering_bg,
    notify_attestering_request,
    notify_incoming_invoice,
    notify_incoming_invoice_bg,
    notify_unpaid_invoice,
    notify_unplanned_bill_due,
    schedule_agent_approval_push,
    schedule_attestering_push,
    schedule_incoming_invoice_push,
)
from .preferences import (
    _active_member_company_ids,
    _active_psd2_company_ids,
    _sanitize_device_name,
    _validate_tokens,
    get_preferences,
    list_devices,
    register_device,
    unregister_device,
    update_preferences,
)
from .sweeps import (
    _mva_period_types_for_company,
    sweep_deadlines,
    sweep_once,
    sweep_regularly,
)

__all__ = [
    "_ACTIVE_CONSENT_STATUSES",
    "_DELIVERY_LOG_RETENTION_DAYS",
    "_EXPO_TOKEN_RE",
    "_FIRST_SWEEP_DELAY_SECONDS",
    "_INSTALLATION_ID_RE",
    "_NATIVE_TOKEN_RE",
    "_PENDING_PUSH_TASKS",
    "_UTC",
    "PreferencesSnapshot",
    "SweepSummary",
    "TestPushResult",
    "_Recipient",
    "_active_member_company_ids",
    "_active_psd2_company_ids",
    "_agent_approval_payload",
    "_attestering_payload",
    "_category_enabled",
    "_claim_dedupe_key",
    "_company_has_active_device",
    "_eligible_company_recipients",
    "_incoming_invoice_payload",
    "_mva_period_types_for_company",
    "_resolve_sessions",
    "_role_has_ledger_read",
    "_sanitize_device_name",
    "_unpaid_invoice_payload",
    "_unplanned_bill_payload",
    "_user_has_active_device",
    "_validate_tokens",
    "dispatch_agent_approval_task",
    "dispatch_to_recipient",
    "get_preferences",
    "get_settings",
    "list_devices",
    "logger",
    "notify_agent_approval",
    "notify_agent_approval_bg",
    "notify_attestering_bg",
    "notify_attestering_request",
    "notify_incoming_invoice",
    "notify_incoming_invoice_bg",
    "notify_unpaid_invoice",
    "notify_unplanned_bill_due",
    "parse_deadline_stages",
    "parse_supplier_due_hours",
    "parse_unpaid_invoice_stages",
    "prune_old_delivery_logs",
    "register_device",
    "schedule_agent_approval_push",
    "schedule_attestering_push",
    "schedule_incoming_invoice_push",
    "send_test_notification",
    "serialize_deadline_stages",
    "serialize_supplier_due_hours",
    "serialize_unpaid_invoice_stages",
    "sweep_deadlines",
    "sweep_once",
    "sweep_regularly",
    "unregister_device",
    "update_preferences",
]
