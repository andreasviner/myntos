"""Customer groups, mass draft invoicing, scheduled auto-purring plans, and
debt-collection (inkasso) hand-off bundles.

Key accounting invariants:
- Mass invoicing **always** creates draft :class:`SalesDocument` rows
  (``status = utkast``) in one atomic transaction; it never auto-issues or
  posts silently to the general ledger.
- Auto-purring plans enforce Norwegian statutory intervals (inkassoforskriften
  §§ 1-2/1-3 and inkassoloven § 9) and delegate every actual reminder creation
  to :mod:`myntos.domain.faktura.reminders`.
- Debt-collection hand-off bundles compute exact remaining principal, prior
  statutory fees/interest, and unbilled accrued default interest using ``Decimal``
  arithmetic and flag whether the mandatory 14-day ``inkassovarsel`` deadline
  under inkassoloven § 10 has elapsed.
"""

from __future__ import annotations

from .auto_purring import (
    DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS,
    AutoPurringPlanView,
    AutoPurringPreviewResult,
    AutoPurringRunResult,
    AutoPurringSweepSummary,
    CreatedAutoPurringRecord,
    DueAutoPurringItem,
    _plan_to_view,
    _recommended_next_kind,
    get_auto_purring_plan,
    preview_due_auto_purring,
    run_due_auto_purring,
    sweep_due_auto_purring,
    sweep_regularly,
    upsert_auto_purring_plan,
)
from .groups import (
    _group_name_exists,
    _resolve_mass_buyer_is_business,
    _validate_group_fields,
    add_group_members,
    create_customer_group,
    create_mass_invoice_drafts,
    delete_customer_group,
    get_customer_group,
    list_customer_groups,
    remove_group_member,
    update_customer_group,
)
from .inkasso import (
    InkassoCase,
    InkassoExportBundle,
    InkassoReminderHistoryItem,
    _csv_safe,
    _norwegian_decimal,
    build_inkasso_export_bundle,
)

__all__ = [
    "DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS",
    "AutoPurringPlanView",
    "AutoPurringPreviewResult",
    "AutoPurringRunResult",
    "AutoPurringSweepSummary",
    "CreatedAutoPurringRecord",
    "DueAutoPurringItem",
    "InkassoCase",
    "InkassoExportBundle",
    "InkassoReminderHistoryItem",
    "_csv_safe",
    "_group_name_exists",
    "_norwegian_decimal",
    "_plan_to_view",
    "_recommended_next_kind",
    "_resolve_mass_buyer_is_business",
    "_validate_group_fields",
    "add_group_members",
    "build_inkasso_export_bundle",
    "create_customer_group",
    "create_mass_invoice_drafts",
    "delete_customer_group",
    "get_auto_purring_plan",
    "get_customer_group",
    "list_customer_groups",
    "preview_due_auto_purring",
    "remove_group_member",
    "run_due_auto_purring",
    "sweep_due_auto_purring",
    "sweep_regularly",
    "update_customer_group",
    "upsert_auto_purring_plan",
]
