import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api, type CompanyMember, type ProjectAccess, type TeamWeeklyOverview } from './api';
import {
  canSaveProjectAccess,
  createProjectAccessController,
  renderPresetsPanel,
  renderTeamWeekPanel,
} from './godkjenning_panels';

const MEMBERS: CompanyMember[] = [
  { user_id: 10, email: 'a@example.com', full_name: 'Alice', role: 'member', is_self: false },
  { user_id: 20, email: 'b@example.com', full_name: 'Bob', role: 'ansatt', is_self: false },
];

function makeAccess(projectId: number, restrictMembers: boolean, memberIds: number[]): ProjectAccess {
  return {
    company_id: 7,
    project_id: projectId,
    project_code: `P-${projectId}`,
    project_name: `Project ${projectId}`,
    restrict_members: restrictMembers,
    members: MEMBERS.filter((m) => memberIds.includes(m.user_id)).map((m) => ({
      user_id: m.user_id,
      full_name: m.full_name,
      email: m.email,
      role: m.role,
    })),
  };
}

describe('canSaveProjectAccess', () => {
  it('requires loaded members and a cached access record matching the selected project', () => {
    const projectA = makeAccess(1, true, [10]);
    expect(canSaveProjectAccess(projectA, 1, true)).toBe(true);
    expect(canSaveProjectAccess(projectA, 2, true)).toBe(false);
    expect(canSaveProjectAccess(null, 1, true)).toBe(false);
    expect(canSaveProjectAccess(projectA, 1, false)).toBe(false);
    expect(canSaveProjectAccess(projectA, 0, true)).toBe(false);
  });
});

describe('createProjectAccessController', () => {
  it('clears cachedProjectAccess and disables save when switching to a project whose fetch fails', async () => {
    let selectedProjectId = 1;
    let restrictChecked = false;
    let saveDisabled = true;
    let renderedIds: number[] = [];
    let membersBoxCleared = 0;

    const projectA = makeAccess(1, true, [10]);
    const fetchAccess = vi
      .fn<(_cid: number, _pid: number) => Promise<ProjectAccess>>()
      .mockResolvedValueOnce(projectA)
      .mockRejectedValueOnce(new ApiError(503, 'network error', 'server_error'));
    const saveAccess = vi.fn<
      (_cid: number, _pid: number, _restrict: boolean, _ids: number[]) => Promise<ProjectAccess>
    >();
    const onShowBanner = vi.fn();
    const onUnexpectedError = vi.fn();

    const ctrl = createProjectAccessController({
      getCompanyId: () => 7,
      getMembers: () => MEMBERS,
      isMembersLoaded: () => true,
      getSelectedProjectId: () => selectedProjectId,
      getRestrictChecked: () => restrictChecked,
      setRestrictChecked: (v) => {
        restrictChecked = v;
      },
      getSelectedUserIds: () => renderedIds,
      setSaveDisabled: (v) => {
        saveDisabled = v;
      },
      clearMembersBox: () => {
        membersBoxCleared += 1;
        renderedIds = [];
      },
      showMembersMissing: vi.fn(),
      renderAccess: (access) => {
        restrictChecked = access.restrict_members;
        renderedIds = access.members.map((m) => m.user_id);
      },
      fetchAccess,
      saveAccess,
      onShowBanner,
      onUnexpectedError,
    });

    await ctrl.load(1);
    expect(ctrl.getCachedAccess()).toEqual(projectA);
    expect(restrictChecked).toBe(true);
    expect(renderedIds).toEqual([10]);
    expect(saveDisabled).toBe(false);

    // Switch to Project 2 and fail the fetch: Project 1's state must not linger or be savable.
    selectedProjectId = 2;
    await ctrl.load(2);
    expect(ctrl.getCachedAccess()).toBeNull();
    expect(restrictChecked).toBe(false);
    expect(renderedIds).toEqual([]);
    expect(membersBoxCleared).toBeGreaterThanOrEqual(2);
    expect(saveDisabled).toBe(true);
    expect(onUnexpectedError).toHaveBeenCalledTimes(1);
    expect(onShowBanner).toHaveBeenCalledWith('network error', 'err');

    // Even a forced save attempt must refuse when cachedAccess does not match selected project.
    await ctrl.save();
    expect(saveAccess).not.toHaveBeenCalled();
  });

  it('updates cachedProjectAccess on save so subsequent re-renders reflect saved access', async () => {
    let selectedProjectId = 1;
    let restrictChecked = false;
    let saveDisabled = true;
    let renderedIds: number[] = [];

    const initial = makeAccess(1, false, []);
    const updated = makeAccess(1, true, [20]);
    const fetchAccess = vi.fn().mockResolvedValue(initial);
    const saveAccess = vi.fn().mockResolvedValue(updated);
    const onShowBanner = vi.fn();

    const ctrl = createProjectAccessController({
      getCompanyId: () => 7,
      getMembers: () => MEMBERS,
      isMembersLoaded: () => true,
      getSelectedProjectId: () => selectedProjectId,
      getRestrictChecked: () => restrictChecked,
      setRestrictChecked: (v) => {
        restrictChecked = v;
      },
      getSelectedUserIds: () => [20],
      setSaveDisabled: (v) => {
        saveDisabled = v;
      },
      clearMembersBox: () => {
        renderedIds = [];
      },
      showMembersMissing: vi.fn(),
      renderAccess: (access) => {
        restrictChecked = access.restrict_members;
        renderedIds = access.members.map((m) => m.user_id);
      },
      fetchAccess,
      saveAccess,
      onShowBanner,
      onUnexpectedError: vi.fn(),
    });

    await ctrl.load(1);
    expect(restrictChecked).toBe(false);
    expect(renderedIds).toEqual([]);
    expect(saveDisabled).toBe(false);

    restrictChecked = true;
    await ctrl.save();
    expect(saveAccess).toHaveBeenCalledWith(7, 1, true, [20]);
    expect(ctrl.getCachedAccess()).toEqual(updated);
    expect(saveDisabled).toBe(false);

    // Simulate a LANG_EVENT re-render: must display updated state, not stale pre-save state.
    restrictChecked = false;
    renderedIds = [];
    ctrl.render();
    expect(restrictChecked).toBe(true);
    expect(renderedIds).toEqual([20]);

    // Switching project selection without loading must prevent save.
    selectedProjectId = 99;
    await ctrl.save();
    expect(saveAccess).toHaveBeenCalledTimes(1);
  });

  it('ignores stale out-of-order fetch responses and blocks save when membersLoaded is false', async () => {
    let selectedProjectId = 1;
    let saveDisabled = true;
    let membersLoaded = true;
    const showMembersMissing = vi.fn();
    let resolveFirst!: (value: ProjectAccess) => void;
    const firstPromise = new Promise<ProjectAccess>((resolve) => {
      resolveFirst = resolve;
    });
    const projectB = makeAccess(2, true, [20]);

    const fetchAccess = vi
      .fn<(_cid: number, _pid: number) => Promise<ProjectAccess>>()
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce(projectB);
    const saveAccess = vi.fn();

    const ctrl = createProjectAccessController({
      getCompanyId: () => 7,
      getMembers: () => MEMBERS,
      isMembersLoaded: () => membersLoaded,
      getSelectedProjectId: () => selectedProjectId,
      getRestrictChecked: () => false,
      setRestrictChecked: vi.fn(),
      getSelectedUserIds: () => [],
      setSaveDisabled: (v) => {
        saveDisabled = v;
      },
      clearMembersBox: vi.fn(),
      showMembersMissing,
      renderAccess: vi.fn(),
      fetchAccess,
      saveAccess,
      onShowBanner: vi.fn(),
      onUnexpectedError: vi.fn(),
    });

    const load1 = ctrl.load(1);
    selectedProjectId = 2;
    await ctrl.load(2);
    resolveFirst(makeAccess(1, false, [10]));
    await load1;

    expect(ctrl.getCachedAccess()).toEqual(projectB);
    expect(saveDisabled).toBe(false);

    membersLoaded = false;
    ctrl.render();
    expect(showMembersMissing).toHaveBeenCalledTimes(1);
    expect(saveDisabled).toBe(true);
    await ctrl.save();
    expect(saveAccess).not.toHaveBeenCalled();
  });

  it('prevents overlapping concurrent save() calls while a save is already in flight', async () => {
    let resolveSave!: (value: ProjectAccess) => void;
    const savePromise = new Promise<ProjectAccess>((resolve) => {
      resolveSave = resolve;
    });
    const projectA = makeAccess(1, false, []);
    const updated = makeAccess(1, true, [10]);
    const saveAccess = vi.fn().mockReturnValue(savePromise);

    const ctrl = createProjectAccessController({
      getCompanyId: () => 7,
      getMembers: () => MEMBERS,
      isMembersLoaded: () => true,
      getSelectedProjectId: () => 1,
      getRestrictChecked: () => true,
      setRestrictChecked: vi.fn(),
      getSelectedUserIds: () => [10],
      setSaveDisabled: vi.fn(),
      clearMembersBox: vi.fn(),
      showMembersMissing: vi.fn(),
      renderAccess: vi.fn(),
      fetchAccess: vi.fn().mockResolvedValue(projectA),
      saveAccess,
      onShowBanner: vi.fn(),
      onUnexpectedError: vi.fn(),
    });

    await ctrl.load(1);
    const firstSave = ctrl.save();
    const secondSave = ctrl.save();
    expect(saveAccess).toHaveBeenCalledTimes(1);
    resolveSave(updated);
    await Promise.all([firstSave, secondSave]);
    expect(ctrl.getCachedAccess()).toEqual(updated);
  });
});

describe('renderPresetsPanel delete error recovery', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('resets the armed confirmation glyph back to × when deleteActivityPreset fails', async () => {
    const buttons: Record<string, unknown>[] = [];
    const makeEl = (tag: string) => {
      const node: Record<string, unknown> = {
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        title: '',
        disabled: false,
        isConnected: true,
        dataset: {} as Record<string, string>,
        children: [] as unknown[],
        append(...nodes: unknown[]) {
          (this.children as unknown[]).push(...nodes);
        },
        appendChild(n: unknown) {
          (this.children as unknown[]).push(n);
          return n;
        },
        replaceChildren(...nodes: unknown[]) {
          this.children = [...nodes];
        },
        setAttribute: vi.fn(),
      };
      if (tag === 'button') buttons.push(node);
      return node;
    };

    vi.stubGlobal('window', { setTimeout: vi.fn(() => 1) });
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeEl(tag),
      createTextNode: (text: string) => ({ textContent: text }),
    });
    vi.spyOn(api, 'deleteActivityPreset').mockRejectedValue(
      new ApiError(400, 'Kan ikke slettes', 'conflict'),
    );
    const onShowBanner = vi.fn();

    renderPresetsPanel({
      companyId: 7,
      presets: [
        { id: 3, company_id: 7, project_id: null, name: 'Utvikling', default_billable: true, sort_order: 0, active: true },
      ],
      boxEl: makeEl('div') as unknown as HTMLElement,
      onShowBanner,
      onReloadPresets: vi.fn().mockResolvedValue(undefined),
    });

    const delBtn = buttons[0]!;
    await (delBtn.onclick as () => Promise<void>)();
    expect(delBtn.textContent).toBe('?');
    expect((delBtn.dataset as Record<string, string>).armed).toBe('true');

    await (delBtn.onclick as () => Promise<void>)();
    expect(delBtn.disabled).toBe(false);
    expect(delBtn.textContent).toBe('×');
    expect((delBtn.dataset as Record<string, string>).armed).toBeUndefined();
    expect(onShowBanner).toHaveBeenCalledWith('Kan ikke slettes', 'err');
  });

  it('uses badge-err for avvist period status in renderTeamWeekPanel', () => {
    const makeEl = (tag: string) => {
      const node: Record<string, unknown> = {
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        children: [] as Record<string, unknown>[],
        append(...nodes: Record<string, unknown>[]) {
          (this.children as Record<string, unknown>[]).push(...nodes);
        },
        appendChild(n: Record<string, unknown>) {
          (this.children as Record<string, unknown>[]).push(n);
          return n;
        },
        replaceChildren(...nodes: Record<string, unknown>[]) {
          this.children = [...nodes];
        },
        setAttribute: vi.fn(),
      };
      return node;
    };
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeEl(tag),
      createTextNode: (text: string) => ({ textContent: text }),
    });

    const bodyEl = makeEl('tbody');
    const overview: TeamWeeklyOverview = {
      company_id: 7,
      iso_year: 2026,
      iso_week: 12,
      week_start: '2026-03-16',
      week_end: '2026-03-22',
      submitted_count: 0,
      approved_count: 0,
      missing_count: 0,
      total_hours: '7.50',
      total_duration_seconds: 27000,
      members: [
        {
          user_id: 1,
          employee_id: 1,
          full_name: 'Kari Nordmann',
          email: 'kari@example.com',
          role: 'ansatt',
          normal_hours_per_week: '37.50',
          total_worked_hours: '7.50',
          total_worked_duration_seconds: 27000,
          normal_hours: '7.50',
          overtime_hours: '0.00',
          avspasering_hours: '0.00',
          period_id: 5,
          period_status: 'avvist',
        },
      ],
    };

    renderTeamWeekPanel({
      overview,
      headingEl: makeEl('strong') as unknown as HTMLElement,
      hoursEl: makeEl('div') as unknown as HTMLElement,
      subEl: makeEl('div') as unknown as HTMLElement,
      appEl: makeEl('div') as unknown as HTMLElement,
      missEl: makeEl('div') as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
    });

    const row = (bodyEl.children as Record<string, unknown>[])[0]!;
    const statusTd = (row.children as Record<string, unknown>[])[4]!;
    const badge = (statusTd.children as Record<string, unknown>[])[0]!;
    expect(badge.className).toBe('badge badge-err');
    expect(badge.textContent).toBe('Avvist');
  });
});
