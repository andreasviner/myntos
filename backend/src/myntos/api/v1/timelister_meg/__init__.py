"""Self-scoped Timelister endpoints for ``timelister.myntos.no``.

Every route here serves strictly the signed-in user's own time entries, active
stopwatch (with pause/resume), weekly timesheet grid (with Norwegian public
holidays and arbeidsmiljøloven § 10-4/10-7 reminders), own timesheet periods
(both payroll-linked employees and contractors without a payroll row), and
strictly non-financial project lists.

Security invariant: ZERO financial or accounting figures ever leave these
endpoints: no hourly billing rates, no NOK totals, no internal cost rates, no
invoice IDs, no payroll run IDs, and no colleagues' entries. Open to the
zero-books ``ansatt`` role (and their own AI agents when allowed) as well as
accounting roles.
"""

from __future__ import annotations

from .routes import router

__all__ = ["router"]
