"""Recurring invoice templates (faste fakturaer / abonnement) domain package."""

from __future__ import annotations

from .placeholders import (
    UpcomingRun,
    advance_date,
    format_period_label,
    placeholder_values,
    render_placeholders,
    upcoming_schedule,
)
from .preview import (
    DeliveryPreview,
    RecurringPreviewResult,
    RecurringPreviewSpec,
    build_preview_document,
    expand_template_lines,
    preview_recurring,
    render_preview_pdf,
)
from .runner import (
    ExecuteRecurringResult,
    RecurringSweepSummary,
    execute_template,
    generate_draft,
    generate_due_drafts,
    sweep_due_automated,
    sweep_regularly,
)
from .templates import (
    UNSET,
    RecurringSetupMissingCode,
    create_recurring,
    delete_recurring,
    get_recurring,
    list_recurring,
    list_runs,
    parse_lines,
    recurring_setup_missing_requirements,
    require_recurring_setup_complete,
    update_recurring,
    validate_and_serialize_lines,
)

__all__ = [
    "UNSET",
    "DeliveryPreview",
    "ExecuteRecurringResult",
    "RecurringPreviewResult",
    "RecurringPreviewSpec",
    "RecurringSetupMissingCode",
    "RecurringSweepSummary",
    "UpcomingRun",
    "advance_date",
    "build_preview_document",
    "create_recurring",
    "delete_recurring",
    "execute_template",
    "expand_template_lines",
    "format_period_label",
    "generate_draft",
    "generate_due_drafts",
    "get_recurring",
    "list_recurring",
    "list_runs",
    "parse_lines",
    "placeholder_values",
    "preview_recurring",
    "recurring_setup_missing_requirements",
    "render_placeholders",
    "render_preview_pdf",
    "require_recurring_setup_complete",
    "sweep_due_automated",
    "sweep_regularly",
    "upcoming_schedule",
    "update_recurring",
    "validate_and_serialize_lines",
]
