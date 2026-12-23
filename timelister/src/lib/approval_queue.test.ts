import { describe, expect, it } from 'vitest';

import type { ManagerTimesheetPeriod } from './api';
import { QUEUE_PAGE_SIZE, selectApprovalQueueSlice } from './approval_queue';

function makePeriod(id: number, status: ManagerTimesheetPeriod['status']): ManagerTimesheetPeriod {
  return {
    id,
    company_id: 1,
    employee_id: id,
    employee_name: `Ansatt ${id}`,
    period_start: '2026-12-01',
    period_end: '2026-12-07',
    status,
    submitted_at: '2026-12-07T16:00:00Z',
    reviewed_at: null,
    reject_reason: null,
    hours: {
      total_worked_hours: '37.50',
      total_worked_duration_seconds: 135000,
      normal_hours: '37.50',
      overtime_50_hours: '0.00',
      overtime_100_hours: '0.00',
      billable_hours: '37.50',
      non_billable_hours: '0.00',
    },
  } as unknown as ManagerTimesheetPeriod;
}

describe('selectApprovalQueueSlice', () => {
  it('sorts waiting (innsendt) periods ahead of historical rows so none are cut off at 40', () => {
    const periods: ManagerTimesheetPeriod[] = [
      // 42 historical approved rows arriving first from the server
      ...Array.from({ length: 42 }, (_, i) => makePeriod(i + 1, 'godkjent')),
      // 5 older waiting periods that previously disappeared past index 40
      ...Array.from({ length: 5 }, (_, i) => makePeriod(100 + i, 'innsendt')),
    ];

    const slice = selectApprovalQueueSlice(periods, QUEUE_PAGE_SIZE);
    expect(slice.pendingCount).toBe(5);
    expect(slice.totalCount).toBe(47);
    expect(slice.visible).toHaveLength(40);
    expect(slice.hiddenCount).toBe(7);
    // All 5 waiting periods are at the very top of visible!
    expect(slice.visible.slice(0, 5).map((p) => p.status)).toEqual([
      'innsendt',
      'innsendt',
      'innsendt',
      'innsendt',
      'innsendt',
    ]);
  });

  it('always displays every pending timesheet even when more than 40 are waiting simultaneously', () => {
    const periods: ManagerTimesheetPeriod[] = [
      ...Array.from({ length: 45 }, (_, i) => makePeriod(i + 1, 'innsendt')),
      ...Array.from({ length: 10 }, (_, i) => makePeriod(200 + i, 'godkjent')),
    ];

    const slice = selectApprovalQueueSlice(periods, QUEUE_PAGE_SIZE);
    expect(slice.pendingCount).toBe(45);
    expect(slice.visible).toHaveLength(45);
    expect(slice.visible.every((p) => p.status === 'innsendt')).toBe(true);
    expect(slice.hiddenCount).toBe(10);

    const expanded = selectApprovalQueueSlice(periods, slice.totalCount);
    expect(expanded.visible).toHaveLength(55);
    expect(expanded.hiddenCount).toBe(0);
  });
});
