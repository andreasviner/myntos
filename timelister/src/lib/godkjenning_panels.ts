/**
 * Manager panels (team week overview, invitations list, project member checkboxes,
 * and activity presets) extracted from `timelister/src/pages/godkjenning.astro`.
 */

import {
  MYNTOS_BASE_URL,
  api,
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
      const resendBtn = document.createElement('button');
      resendBtn.className = 'btn btn-ghost btn-sm';
      resendBtn.type = 'button';
      resendBtn.textContent = t('Ny lenke', 'New link');
      resendBtn.onclick = async () => {
        const idle = resendBtn.textContent ?? '';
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
            err instanceof Error
              ? err.message
              : t('Kunne ikke generere ny lenke.', 'Could not generate new link.'),
            'err',
          );
        } finally {
          resendBtn.disabled = false;
          resendBtn.textContent = idle;
        }
      };

      const revokeBtn = document.createElement('button');
      revokeBtn.className = 'btn btn-ghost btn-sm';
      revokeBtn.type = 'button';
      revokeBtn.textContent = t('Trekk tilbake', 'Revoke');
      revokeBtn.onclick = async () => {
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
        revokeBtn.disabled = true;
        revokeBtn.textContent = t('Trekker tilbake …', 'Revoking …');
        try {
          await api.revokeInvitation(companyId, inv.id);
        } catch (err) {
          onShowBanner(
            err instanceof Error
              ? err.message
              : t('Kunne ikke trekke tilbake invitasjonen.', 'Could not revoke invitation.'),
            'err',
          );
          revokeBtn.disabled = false;
          delete revokeBtn.dataset.armed;
          revokeBtn.className = 'btn btn-ghost btn-sm';
          revokeBtn.textContent = t('Trekk tilbake', 'Revoke');
          return;
        }
        const okMsg = t('Invitasjonen ble trukket tilbake.', 'The invitation was revoked.');
        onShowBanner(okMsg);
        await refreshAfterWrite(onReloadInvitations, onShowBanner, okMsg);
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

export function renderProjectAccessPanel(params: {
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

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'preset-del-btn';
    btn.setAttribute(
      'aria-label',
      t(`Slett aktivitetsmal ${p.name}`, `Delete preset ${p.name}`),
    );
    btn.title = t('Slett', 'Delete');
    btn.textContent = '×';
    btn.onclick = async () => {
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
      btn.disabled = true;
      try {
        await api.deleteActivityPreset(companyId, p.id);
      } catch (err) {
        onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke slette aktiviteten.', 'Could not delete activity.'),
          'err',
        );
        btn.disabled = false;
        return;
      }
      await refreshAfterWrite(
        onReloadPresets,
        onShowBanner,
        t('Aktiviteten ble slettet.', 'Activity deleted.'),
      );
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
