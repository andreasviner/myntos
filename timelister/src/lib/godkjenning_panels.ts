/**
 * Manager panels (team week overview, invitations list, project member checkboxes,
 * and activity presets) extracted from `timelister/src/pages/godkjenning.astro`.
 */

import {
  MYNTOS_BASE_URL,
  ApiError,
  api,
  errorMessage,
  type ActivityPreset,
  type CompanyInvitation,
  type CompanyMember,
  type ProjectAccess,
  type TeamWeeklyOverview,
} from './api';
import { refreshAfterWrite } from './async_guards';
import {
  fmtDateNo,
  fmtDurationOrHours,
  fmtHoursUnit,
  fmtShortDateNo,
  periodStatusLabel,
  roleLabel,
} from './format';
import { t, withLangParam } from './i18n';

const resendingInviteKeys = new Set<string>();
const revokingInviteKeys = new Set<string>();
const deletingPresetKeys = new Set<string>();

export function renderTeamWeekPanel(params: {
  overview: TeamWeeklyOverview;
  headingEl: HTMLElement;
  hoursEl: HTMLElement;
  subEl: HTMLElement;
  appEl: HTMLElement;
  missEl: HTMLElement;
  bodyEl: HTMLElement;
}): void {
  const { overview: ov, headingEl, hoursEl, subEl, appEl, missEl, bodyEl } = params;
  headingEl.textContent = `${t('Uke', 'Week')} ${ov.iso_week} (${fmtShortDateNo(ov.week_start)}–${fmtDateNo(ov.week_end)})`;
  hoursEl.textContent = fmtDurationOrHours(ov.total_duration_seconds, ov.total_hours);
  subEl.textContent = String(ov.submitted_count);
  appEl.textContent = String(ov.approved_count);
  missEl.textContent = String(ov.missing_count);

  bodyEl.replaceChildren(
    ...ov.members.map((m) => {
      const tr = document.createElement('tr');

      const tdPerson = document.createElement('td');
      tdPerson.setAttribute('data-no-translate', '');
      const nameStrong = document.createElement('strong');
      nameStrong.textContent = m.full_name;
      const emailDiv = document.createElement('div');
      emailDiv.className = 'muted-sm';
      emailDiv.textContent = m.email ?? '';
      tdPerson.append(nameStrong, emailDiv);

      const tdRole = document.createElement('td');
      tdRole.textContent = m.role ? roleLabel(m.role) : t('Ansatt (lønn)', 'Employee (payroll)');

      const tdWorked = document.createElement('td');
      tdWorked.className = 'num';
      tdWorked.textContent = fmtDurationOrHours(
        m.total_worked_duration_seconds,
        m.total_worked_hours,
      );

      const tdOt = document.createElement('td');
      tdOt.className = 'num';
      tdOt.textContent = fmtHoursUnit(m.overtime_hours);

      const tdStatus = document.createElement('td');
      const badge = document.createElement('span');
      const cls =
        m.period_status === 'godkjent' || m.period_status === 'overfort_lonn'
          ? 'badge-ok'
          : m.period_status === 'innsendt'
            ? 'badge-warn'
            : m.period_status === 'avvist'
              ? 'badge-err'
              : '';
      badge.className = cls ? `badge ${cls}` : 'badge';
      badge.textContent = periodStatusLabel(m.period_status);
      tdStatus.appendChild(badge);

      tr.append(tdPerson, tdRole, tdWorked, tdOt, tdStatus);
      return tr;
    }),
  );
}

export function renderInvitationsPanel(params: {
  companyId: number;
  invitations: readonly CompanyInvitation[];
  boxEl: HTMLElement;
  inviteLinkInputEl: HTMLInputElement;
  inviteLinkBoxEl: HTMLElement;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onReloadInvitations: () => Promise<void>;
}): void {
  const {
    companyId,
    invitations,
    boxEl,
    inviteLinkInputEl,
    inviteLinkBoxEl,
    onShowBanner,
    onReloadInvitations,
  } = params;
  if (invitations.length === 0) {
    boxEl.textContent = t('Ingen ventende invitasjoner.', 'No pending invitations.');
    return;
  }

  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const table = document.createElement('table');
  table.className = 'data-table';
  const thead = document.createElement('thead');
  const hRow = document.createElement('tr');
  for (const [heading, cls] of [
    [t('E-post', 'Email'), ''],
    [t('Rolle', 'Role'), ''],
    ['Portal', ''],
    [t('Utløper', 'Expires'), ''],
    ['', 'actions-col'],
  ]) {
    const th = document.createElement('th');
    if (cls) th.className = cls;
    th.textContent = heading;
    hRow.appendChild(th);
  }
  thead.appendChild(hRow);

  const tbody = document.createElement('tbody');
  for (const inv of invitations) {
    const tr = document.createElement('tr');

    const tdEmail = document.createElement('td');
    tdEmail.setAttribute('data-no-translate', '');
    tdEmail.textContent = inv.full_name ? `${inv.email} (${inv.full_name})` : inv.email;

    const tdRole = document.createElement('td');
    tdRole.textContent = roleLabel(inv.role);

    const tdPortal = document.createElement('td');
    tdPortal.textContent = inv.portal ?? t('standard', 'default');

    const tdExp = document.createElement('td');
    tdExp.className = 'mono-cell';
    tdExp.textContent = fmtDateNo(inv.expires_at);

    const tdAct = document.createElement('td');
    tdAct.className = 'actions-col';
    const rowActions = document.createElement('div');
    rowActions.className = 'row-actions';

    if (inv.role === 'ansatt') {
      const invKey = `${companyId}:${inv.id}`;
      const isResending = resendingInviteKeys.has(invKey);
      const isRevoking = revokingInviteKeys.has(invKey);

      const resendBtn = document.createElement('button');
      resendBtn.className = 'btn btn-ghost btn-sm';
      resendBtn.type = 'button';
      resendBtn.setAttribute('data-no-translate', '');
      resendBtn.disabled = isResending;
      resendBtn.textContent = isResending
        ? t('Genererer …', 'Generating …')
        : t('Ny lenke', 'New link');
      resendBtn.onclick = async () => {
        if (resendBtn.disabled || resendingInviteKeys.has(invKey)) return;
        resendingInviteKeys.add(invKey);
        resendBtn.disabled = true;
        resendBtn.textContent = t('Genererer …', 'Generating …');
        try {
          const res = await api.resendInvitation(companyId, inv.id);
          if (res.invite_url) {
            inviteLinkInputEl.value = res.invite_url;
            inviteLinkBoxEl.hidden = false;
          }
          onShowBanner(t('Ny invitasjonslenke generert.', 'New invitation link generated.'));
        } catch (err) {
          onShowBanner(
            errorMessage(err, t('Kunne ikke generere ny lenke.', 'Could not generate new link.')),
            'err',
          );
        } finally {
          resendingInviteKeys.delete(invKey);
          resendBtn.disabled = false;
          resendBtn.textContent = t('Ny lenke', 'New link');
        }
      };

      const revokeBtn = document.createElement('button');
      revokeBtn.className = 'btn btn-ghost btn-sm';
      revokeBtn.type = 'button';
      revokeBtn.setAttribute('data-no-translate', '');
      revokeBtn.disabled = isRevoking;
      revokeBtn.textContent = isRevoking
        ? t('Trekker tilbake …', 'Revoking …')
        : t('Trekk tilbake', 'Revoke');
      revokeBtn.onclick = async () => {
        if (revokeBtn.disabled || revokingInviteKeys.has(invKey)) return;
        if (revokeBtn.dataset.armed !== 'true') {
          revokeBtn.dataset.armed = 'true';
          revokeBtn.className = 'btn btn-danger btn-sm';
          revokeBtn.textContent = t('Bekreft', 'Confirm');
          window.setTimeout(() => {
            if (revokeBtn.isConnected && revokeBtn.dataset.armed === 'true') {
              delete revokeBtn.dataset.armed;
              revokeBtn.className = 'btn btn-ghost btn-sm';
              revokeBtn.textContent = t('Trekk tilbake', 'Revoke');
            }
          }, 5000);
          return;
        }
        revokingInviteKeys.add(invKey);
        revokeBtn.disabled = true;
        revokeBtn.textContent = t('Trekker tilbake …', 'Revoking …');
        try {
          await api.revokeInvitation(companyId, inv.id);
        } catch (err) {
          revokingInviteKeys.delete(invKey);
          onShowBanner(
            errorMessage(
              err,
              t('Kunne ikke trekke tilbake invitasjonen.', 'Could not revoke invitation.'),
            ),
            'err',
          );
          revokeBtn.disabled = false;
          delete revokeBtn.dataset.armed;
          revokeBtn.className = 'btn btn-ghost btn-sm';
          revokeBtn.textContent = t('Trekk tilbake', 'Revoke');
          return;
        }
        revokeBtn.textContent = t('Trukket tilbake', 'Revoked');
        const okMsg = t('Invitasjonen ble trukket tilbake.', 'The invitation was revoked.');
        onShowBanner(okMsg);
        try {
          await refreshAfterWrite(onReloadInvitations, onShowBanner, okMsg);
        } finally {
          revokingInviteKeys.delete(invKey);
        }
      };

      rowActions.append(resendBtn, revokeBtn);
    } else {
      const link = document.createElement('a');
      link.className = 'btn btn-ghost btn-sm';
      link.href = withLangParam(`${MYNTOS_BASE_URL}/organisasjon/#tilgang`);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = t('Administrer i Myntos ↗', 'Manage in Myntos ↗');
      rowActions.appendChild(link);
    }

    tdAct.appendChild(rowActions);
    tr.append(tdEmail, tdRole, tdPortal, tdExp, tdAct);
    tbody.appendChild(tr);
  }

  table.append(thead, tbody);
  wrap.appendChild(table);
  boxEl.replaceChildren(wrap);
}

export function canSaveProjectAccess(
  access: ProjectAccess | null,
  selectedProjectId: number,
  membersLoaded: boolean,
): boolean {
  return (
    membersLoaded &&
    selectedProjectId > 0 &&
    access !== null &&
    access.project_id === selectedProjectId
  );
}

export interface ProjectAccessControllerDeps {
  getCompanyId: () => number | null;
  getMembers: () => readonly CompanyMember[];
  isMembersLoaded: () => boolean;
  getSelectedProjectId: () => number;
  getRestrictChecked: () => boolean;
  setRestrictChecked: (checked: boolean) => void;
  getSelectedUserIds: () => number[];
  setSaveDisabled: (disabled: boolean) => void;
  clearMembersBox: () => void;
  showMembersMissing: () => void;
  renderAccess: (access: ProjectAccess, members: readonly CompanyMember[]) => void;
  fetchAccess: (companyId: number, projectId: number) => Promise<ProjectAccess>;
  saveAccess: (
    companyId: number,
    projectId: number,
    restrictMembers: boolean,
    userIds: number[],
  ) => Promise<ProjectAccess>;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onUnexpectedError: (err: unknown) => void;
}

export interface ProjectAccessController {
  render: () => void;
  load: (projectId: number) => Promise<void>;
  save: () => Promise<void>;
  reset: () => void;
  getCachedAccess: () => ProjectAccess | null;
}

export function createProjectAccessController(
  deps: ProjectAccessControllerDeps,
): ProjectAccessController {
  let cachedAccess: ProjectAccess | null = null;
  let loadGen = 0;
  let saving = false;

  function syncSaveDisabled(): void {
    deps.setSaveDisabled(
      saving ||
        !canSaveProjectAccess(cachedAccess, deps.getSelectedProjectId(), deps.isMembersLoaded()),
    );
  }

  function render(): void {
    if (!cachedAccess) return;
    if (!deps.isMembersLoaded()) {
      deps.showMembersMissing();
      deps.setSaveDisabled(true);
      return;
    }
    deps.renderAccess(cachedAccess, deps.getMembers());
  }

  function reset(): void {
    loadGen++;
    cachedAccess = null;
    deps.setRestrictChecked(false);
    deps.clearMembersBox();
    deps.setSaveDisabled(true);
  }

  async function load(projectId: number): Promise<void> {
    const companyId = deps.getCompanyId();
    if (companyId === null) return;
    const gen = ++loadGen;
    cachedAccess = null;
    deps.setRestrictChecked(false);
    deps.clearMembersBox();
    deps.setSaveDisabled(true);
    try {
      const nextAccess = await deps.fetchAccess(companyId, projectId);
      if (gen !== loadGen) return;
      cachedAccess = nextAccess;
      render();
    } catch (err) {
      if (gen !== loadGen) return;
      cachedAccess = null;
      deps.clearMembersBox();
      deps.onUnexpectedError(err);
      deps.onShowBanner(
        err instanceof ApiError && err.message.trim() !== ''
          ? err.message
          : t('Kunne ikke hente prosjekttilgang.', 'Could not load project access.'),
        'err',
      );
    } finally {
      if (gen === loadGen) syncSaveDisabled();
    }
  }

  async function save(): Promise<void> {
    if (saving) return;
    const companyId = deps.getCompanyId();
    const pid = deps.getSelectedProjectId();
    if (companyId === null || !canSaveProjectAccess(cachedAccess, pid, deps.isMembersLoaded())) {
      return;
    }
    const saveGen = loadGen;
    const restrict = deps.getRestrictChecked();
    const userIds = deps.getSelectedUserIds();
    saving = true;
    deps.setSaveDisabled(true);
    try {
      const updated = await deps.saveAccess(companyId, pid, restrict, userIds);
      if (saveGen === loadGen && deps.getSelectedProjectId() === updated.project_id) {
        cachedAccess = updated;
        render();
      }
      deps.onShowBanner(t('Prosjekttilgang oppdatert.', 'Project access updated.'));
    } catch (err) {
      deps.onShowBanner(
        errorMessage(err, t('Kunne ikke lagre tilgang.', 'Could not save access.')),
        'err',
      );
    } finally {
      saving = false;
      if (saveGen === loadGen) syncSaveDisabled();
    }
  }

  return {
    render,
    load,
    save,
    reset,
    getCachedAccess: () => cachedAccess,
  };
}

export function createDomProjectAccessController(params: {
  getCompanyId: () => number | null;
  getMembers: () => readonly CompanyMember[];
  isMembersLoaded: () => boolean;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onUnexpectedError: (err: unknown) => void;
}): ProjectAccessController {
  const byId = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  return createProjectAccessController({
    ...params,
    getSelectedProjectId: () => Number(byId<HTMLSelectElement>('pa-project').value),
    getRestrictChecked: () => byId<HTMLInputElement>('pa-restrict').checked,
    setRestrictChecked: (checked) => {
      byId<HTMLInputElement>('pa-restrict').checked = checked;
    },
    getSelectedUserIds: () =>
      Array.from(document.querySelectorAll<HTMLInputElement>('.pa-user-chk:checked')).map((c) =>
        Number(c.value),
      ),
    setSaveDisabled: (disabled) => {
      byId<HTMLButtonElement>('btn-save-pa').disabled = disabled;
    },
    clearMembersBox: () => {
      byId('pa-members-box').replaceChildren();
    },
    showMembersMissing: () => {
      byId('pa-members-box').textContent = t(
        'Kunne ikke hente medlemslisten. Last siden på nytt før du endrer prosjekttilgang.',
        'Could not load the member list. Reload the page before changing project access.',
      );
    },
    renderAccess: (access, companyMembers) => {
      renderProjectAccessPanel({
        access,
        members: companyMembers,
        restrictCheckboxEl: byId<HTMLInputElement>('pa-restrict'),
        membersBoxEl: byId('pa-members-box'),
      });
    },
    fetchAccess: (companyId, projectId) => api.getProjectAccess(companyId, projectId),
    saveAccess: (companyId, projectId, restrict, userIds) =>
      api.setProjectAccess(companyId, projectId, restrict, userIds),
  });
}

function renderProjectAccessPanel(params: {
  access: ProjectAccess;
  members: readonly CompanyMember[];
  restrictCheckboxEl: HTMLInputElement;
  membersBoxEl: HTMLElement;
}): void {
  const { access, members, restrictCheckboxEl, membersBoxEl } = params;
  restrictCheckboxEl.checked = access.restrict_members;
  const allowed = new Set(access.members.map((m) => m.user_id));

  membersBoxEl.replaceChildren(
    ...members.map((m) => {
      const label = document.createElement('label');
      label.className = 'checkbox-inline member-check-row';

      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.className = 'pa-user-chk';
      chk.value = String(m.user_id);
      chk.checked = allowed.has(m.user_id);

      const textSpan = document.createElement('span');
      const nameSpan = document.createElement('span');
      nameSpan.setAttribute('data-no-translate', '');
      nameSpan.textContent = m.full_name;
      const roleSpan = document.createElement('span');
      roleSpan.className = 'muted-sm';
      roleSpan.textContent = `(${roleLabel(m.role)})`;
      textSpan.append(nameSpan, document.createTextNode(' '), roleSpan);

      label.append(chk, textSpan);
      return label;
    }),
  );
}

export function renderPresetsPanel(params: {
  companyId: number;
  presets: readonly ActivityPreset[];
  boxEl: HTMLElement;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onReloadPresets: () => Promise<void>;
}): void {
  const { companyId, presets, boxEl, onShowBanner, onReloadPresets } = params;
  if (presets.length === 0) {
    boxEl.textContent = t(
      'Ingen aktivitetsmaler opprettet ennå.',
      'No activity presets created yet.',
    );
    return;
  }

  const chipRow = document.createElement('div');
  chipRow.className = 'chip-row';
  for (const p of presets) {
    const pill = document.createElement('span');
    pill.className = 'badge preset-pill';

    const nameSpan = document.createElement('span');
    nameSpan.setAttribute('data-no-translate', '');
    nameSpan.textContent = p.name;

    const presetKey = `${companyId}:${p.id}`;
    const isDeleting = deletingPresetKeys.has(presetKey);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'preset-del-btn';
    btn.setAttribute(
      'aria-label',
      t(`Slett aktivitetsmal ${p.name}`, `Delete preset ${p.name}`),
    );
    btn.title = t('Slett', 'Delete');
    btn.disabled = isDeleting;
    btn.textContent = '×';
    btn.onclick = async () => {
      if (btn.disabled || deletingPresetKeys.has(presetKey)) return;
      if (btn.dataset.armed !== 'true') {
        btn.dataset.armed = 'true';
        btn.textContent = '?';
        btn.title = t('Trykk en gang til for å slette', 'Press again to delete');
        window.setTimeout(() => {
          if (btn.isConnected && btn.dataset.armed === 'true') {
            delete btn.dataset.armed;
            btn.textContent = '×';
            btn.title = t('Slett', 'Delete');
          }
        }, 4000);
        return;
      }
      deletingPresetKeys.add(presetKey);
      btn.disabled = true;
      try {
        await api.deleteActivityPreset(companyId, p.id);
      } catch (err) {
        deletingPresetKeys.delete(presetKey);
        onShowBanner(
          errorMessage(err, t('Kunne ikke slette aktiviteten.', 'Could not delete activity.')),
          'err',
        );
        btn.disabled = false;
        delete btn.dataset.armed;
        btn.textContent = '×';
        btn.title = t('Slett', 'Delete');
        return;
      }
      delete btn.dataset.armed;
      btn.textContent = '×';
      try {
        await refreshAfterWrite(
          onReloadPresets,
          onShowBanner,
          t('Aktiviteten ble slettet.', 'Activity deleted.'),
        );
      } finally {
        deletingPresetKeys.delete(presetKey);
      }
    };

    pill.append(nameSpan, document.createTextNode(' '), btn);
    chipRow.appendChild(pill);
  }
  boxEl.replaceChildren(chipRow);
}

export async function copyInviteLink(
  value: string,
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void,
): Promise<void> {
  const manualHint = t(
    'Kunne ikke kopiere automatisk. Merk lenken og kopier den manuelt.',
    'Could not copy automatically. Select the link and copy it manually.',
  );
  if (!navigator.clipboard?.writeText) {
    onShowBanner(manualHint, 'warn');
    return;
  }
  try {
    await navigator.clipboard.writeText(value);
    onShowBanner(
      t('Invitasjonslenke kopiert til utklippstavlen.', 'Invitation link copied to clipboard.'),
    );
  } catch {
    onShowBanner(manualHint, 'warn');
  }
}
