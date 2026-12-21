"""Self-scoped time tracking domain service for ``timelister.myntos.no``.

Every query and mutation here is strictly bounded to the signed-in caller
(``user.id`` and their optional linked ``Employee`` row on ``company.id``) and
returns ZERO financial or accounting figures: no hourly billing rates, no NOK
amounts, no internal cost rates, no invoice IDs, no payroll run IDs, and no
colleagues' entries.

Also re-exports the manager-only helpers used by the approval & setup tab of
``timelister.myntos.no``: per-project member allow-lists, activity presets,
bulk timesheet approval, and team weekly overview.
"""

from __future__ import annotations

from ._types import (
    ZERO,
    ProjectAccessView,
    ProjectMemberView,
    SelfActivityPresetView,
    SelfProjectSummaryRow,
    SelfProjectView,
    SelfSummaryView,
    SelfWeeklyDayView,
    SelfWeeklyTimesheetView,
    TeamMemberWeekRow,
    TeamWeeklyOverview,
    resolve_own_employee,
)
from .entries import (
    assert_project_allowed,
    copy_previous_week,
    create_self_time_entry,
    delete_self_time_entry,
    list_allowed_projects,
    update_self_time_entry,
)
from .manager import (
    bulk_approve_timesheet_periods,
    create_activity_preset,
    delete_activity_preset,
    get_project_access,
    get_team_weekly_overview,
    list_activity_presets,
    set_project_access,
)
from .views import (
    get_self_summary,
    get_self_weekly_timesheet,
    list_self_timesheet_periods,
    render_self_summary_csv,
    submit_self_timesheet_period,
)

__all__ = [
    "ZERO",
    "ProjectAccessView",
    "ProjectMemberView",
    "SelfActivityPresetView",
    "SelfProjectSummaryRow",
    "SelfProjectView",
    "SelfSummaryView",
    "SelfWeeklyDayView",
    "SelfWeeklyTimesheetView",
    "TeamMemberWeekRow",
    "TeamWeeklyOverview",
    "assert_project_allowed",
    "bulk_approve_timesheet_periods",
    "copy_previous_week",
    "create_activity_preset",
    "create_self_time_entry",
    "delete_activity_preset",
    "delete_self_time_entry",
    "get_project_access",
    "get_self_summary",
    "get_self_weekly_timesheet",
    "get_team_weekly_overview",
    "list_activity_presets",
    "list_allowed_projects",
    "list_self_timesheet_periods",
    "render_self_summary_csv",
    "resolve_own_employee",
    "set_project_access",
    "submit_self_timesheet_period",
    "update_self_time_entry",
]
