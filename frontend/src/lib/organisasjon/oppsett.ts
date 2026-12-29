/**
 * Guided company setup checklist («Oppsett») renderer and loader for `/organisasjon/#oppsett`.
 */

import { ApiError, type Company, type CompanySetupStatus, type CompanySetupStep, getCompanySetup } from '../api';
import { showSetupSteps } from '../company';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { tabForOrgHash } from '../orgsearch';
import { canInCompany, safeNext } from '../session';
import { dismissSetupStep, orderSetupSteps, readDismissedSetupSteps, restoreSetupStep, setupBadge } from '../setup';
import { type OrgContext } from './state';

export function createOppsettChecklist(
  ctx: OrgContext,
  jumpToOrgAnchor: (
    rawHash: string,
    options?: { openDetailsId?: string; highlight?: boolean },
  ) => Promise<void>,
) {
  let latestOppsett: CompanySetupStatus | null = null;
  let oppsettLoadSeq = 0;

  function buildSetupStateIcon(
    state: 'done' | 'progress' | 'pending' | 'skipped' | 'locked' | 'optional',
  ): SVGSVGElement {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2.1');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');

    if (state === 'done') {
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M5 13l4 4L19 7');
      svg.append(path);
    } else if (state === 'progress') {
      const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      circle.setAttribute('cx', '12');
      circle.setAttribute('cy', '12');
      circle.setAttribute('r', '8');
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M12 8v4l2.5 2');
      svg.append(circle, path);
    } else if (state === 'pending' || state === 'optional') {
      const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      dot.setAttribute('cx', '12');
      dot.setAttribute('cy', '12');
      dot.setAttribute('r', '4');
      dot.setAttribute('fill', 'currentColor');
      dot.setAttribute('stroke', 'none');
      svg.append(dot);
    } else if (state === 'locked') {
      const shackle = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      shackle.setAttribute('d', 'M8 11V8a4 4 0 0 1 8 0v3');
      const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rect.setAttribute('x', '5');
      rect.setAttribute('y', '11');
      rect.setAttribute('width', '14');
      rect.setAttribute('height', '9');
      rect.setAttribute('rx', '2');
      svg.append(shackle, rect);
    } else {
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      line.setAttribute('d', 'M7 12h10');
      svg.append(line);
    }
    return svg;
  }

  function buildSetupRow(
    data: CompanySetupStatus,
    step: CompanySetupStep,
    options: {
      dismissed: ReadonlySet<string>;
      allowSkip: boolean;
      optionalStyle: boolean;
      usePrimaryCta: boolean;
    },
  ): HTMLLIElement {
    const isLocked = step.status === 'krever_plan';
    const isSkipped =
      options.allowSkip && !step.completed && !isLocked && options.dismissed.has(step.code);
    const rowState: 'done' | 'progress' | 'pending' | 'skipped' | 'locked' | 'optional' = isLocked
      ? 'locked'
      : step.completed
        ? 'done'
        : isSkipped
          ? 'skipped'
          : step.status === 'pagaar'
            ? 'progress'
            : options.optionalStyle
              ? 'optional'
              : 'pending';

    const li = document.createElement('li');
    li.className = 'org-setup-row';
    li.dataset.state = rowState;
    li.dataset.stepCode = step.code;

    const iconWrap = document.createElement('span');
    iconWrap.className = 'org-setup-icon';
    iconWrap.append(buildSetupStateIcon(rowState));

    const body = document.createElement('div');
    body.className = 'org-setup-body';

    const head = document.createElement('div');
    head.className = 'org-setup-head';
    const title = document.createElement('strong');
    title.className = 'org-setup-title';
    title.textContent = step.title;
    head.append(title);

    if (isLocked) {
      const pill = document.createElement('span');
      pill.className = 'org-setup-pill';
      pill.textContent = t('Krever betalt plan', 'Requires paid plan');
      head.append(pill);
    } else if (step.completed) {
      const pill = document.createElement('span');
      pill.className = 'org-setup-pill';
      pill.dataset.tone = 'ok';
      pill.textContent = t('Fullført', 'Completed');
      head.append(pill);
    } else if (isSkipped) {
      const pill = document.createElement('span');
      pill.className = 'org-setup-pill';
      pill.textContent = t('Hoppet over', 'Skipped');
      head.append(pill);
    } else if (step.status === 'pagaar') {
      const pill = document.createElement('span');
      pill.className = 'org-setup-pill';
      pill.dataset.tone = 'warn';
      pill.textContent = t('Pågår', 'In progress');
      head.append(pill);
    } else if (options.optionalStyle) {
      const pill = document.createElement('span');
      pill.className = 'org-setup-pill';
      pill.textContent = t('Ikke satt opp', 'Not set up');
      head.append(pill);
    }

    const desc = document.createElement('p');
    desc.className = 'org-setup-desc';
    desc.textContent = step.description;

    body.append(head, desc);

    if (step.status_note) {
      const note = document.createElement('p');
      note.className = 'org-setup-note';
      note.textContent = step.status_note;
      body.append(note);
    }

    const actions = document.createElement('div');
    actions.className = 'org-setup-actions';

    if (step.can_complete || step.completed || isLocked) {
      const actionLink = document.createElement('a');
      const isActionableActive = !step.completed && !isSkipped && !isLocked && step.can_complete;
      let btnVariant = 'btn-ghost';
      if (isActionableActive && options.usePrimaryCta) {
        btnVariant = 'btn-primary';
      } else if (isActionableActive) {
        btnVariant = 'btn-soft';
      }
      actionLink.className = `btn ${btnVariant} btn-small`;
      actionLink.href = safeNext(step.href);
      actionLink.textContent = step.action_label;

      // Bytt fane direkte på samme side når lenken peker til en seksjon på /organisasjon/.
      if (step.href.startsWith('/organisasjon/#')) {
        const hash = step.href.slice('/organisasjon/'.length);
        const samePageTab = tabForOrgHash(hash);
        if (samePageTab !== null) {
          actionLink.addEventListener('click', (event) => {
            if (
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey ||
              event.button !== 0
            ) {
              return;
            }
            event.preventDefault();
            void jumpToOrgAnchor(hash, { highlight: true });
          });
        }
      }
      actions.append(actionLink);
    }

    if (step.info_href && step.info_label) {
      const infoLink = document.createElement('a');
      infoLink.className = 'org-setup-more';
      infoLink.href = safeNext(step.info_href);
      infoLink.textContent = step.info_label;
      actions.append(infoLink);
    }

    if (options.allowSkip && !step.completed && !isLocked && step.can_complete) {
      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'org-setup-skip';
      toggleBtn.textContent = isSkipped
        ? t('Vis i varsel igjen', 'Show in notice again')
        : t('Hopp over', 'Skip');
      toggleBtn.addEventListener('click', () => {
        if (ctx.state.selskap?.id !== data.company_id) return;
        if (isSkipped) restoreSetupStep(data.company_id, step.code);
        else dismissSetupStep(data.company_id, step.code);
        if (latestOppsett !== null && latestOppsett.company_id === data.company_id) {
          renderOppsett(latestOppsett);
        }
      });
      actions.append(toggleBtn);
    }

    li.append(iconWrap, body, actions);
    return li;
  }

  function renderAdvancedOppsett(data: CompanySetupStatus): void {
    const wrap = document.querySelector<HTMLElement>('#oppsett-avansert');
    const listEl = document.querySelector<HTMLOListElement>('#oppsett-avansert-liste');
    const progressEl = document.querySelector<HTMLElement>('#oppsett-avansert-fremdrift');
    if (wrap === null || listEl === null) return;
    const advanced = data.advanced_steps ?? [];
    if (advanced.length === 0) {
      listEl.replaceChildren();
      show(wrap, false);
      return;
    }
    const doneCount = advanced.filter((step) => step.completed).length;
    if (progressEl !== null) {
      progressEl.textContent = t(
        `${doneCount} av ${advanced.length} satt opp`,
        `${doneCount} of ${advanced.length} set up`,
      );
      show(progressEl, true);
    }
    const emptySet = new Set<string>();
    listEl.replaceChildren();
    for (const step of advanced) {
      listEl.append(
        buildSetupRow(data, step, {
          dismissed: emptySet,
          allowSkip: false,
          optionalStyle: true,
          usePrimaryCta: false,
        }),
      );
    }
    show(wrap, true);
  }

  function paintOppsettCounts(data: CompanySetupStatus): void {
    const dismissed = readDismissedSetupSteps(data.company_id);
    const actionablePending = data.steps
      .filter(
        (step) =>
          !step.completed &&
          step.status !== 'krever_plan' &&
          step.can_complete &&
          !dismissed.has(step.code),
      )
      .map((step) => step.code);
    const badgeText = setupBadge(actionablePending.length);
    const tabCount = el<HTMLElement>('#tab-oppsett-count');
    tabCount.textContent = badgeText;
    show(tabCount, badgeText !== '');
    showSetupSteps(actionablePending);
  }

  function renderOppsett(data: CompanySetupStatus): void {
    latestOppsett = data;
    const progressEl = el<HTMLElement>('#oppsett-fremdrift');
    const barWrap = el<HTMLElement>('#oppsett-bar-wrap');
    const meter = el<HTMLMeterElement>('#oppsett-meter');
    const readOnlyHint = el<HTMLElement>('#oppsett-les');
    const doneBox = el<HTMLElement>('#oppsett-ferdig');
    const listEl = el<HTMLOListElement>('#oppsett-liste');
    const statusEl = el<HTMLParagraphElement>('#oppsett-status');

    clearStatus(statusEl);
    paintOppsettCounts(data);
    renderAdvancedOppsett(data);

    const hasSteps = data.steps.length > 0;
    const canManageAny = data.steps.some((step) => step.can_complete);
    show(readOnlyHint, hasSteps && !canManageAny);

    if (!hasSteps) {
      progressEl.textContent = '';
      show(progressEl, false);
      show(barWrap, false);
      show(listEl, false);
      show(doneBox, true);
      return;
    }

    progressEl.textContent = t(
      `${data.completed_count} av ${data.total_count} fullført`,
      `${data.completed_count} of ${data.total_count} completed`,
    );
    show(progressEl, true);

    meter.max = Math.max(1, data.total_count);
    meter.value = data.completed_count;
    show(barWrap, true);
    show(doneBox, data.all_done);

    const dismissed = readDismissedSetupSteps(data.company_id);
    const ordered = orderSetupSteps(data.steps, dismissed);
    listEl.replaceChildren();

    let firstPrimaryAssigned = false;

    for (const step of ordered) {
      const isActionableActive =
        !step.completed &&
        step.status !== 'krever_plan' &&
        !dismissed.has(step.code) &&
        step.can_complete;
      const usePrimary = isActionableActive && !firstPrimaryAssigned;
      if (usePrimary) firstPrimaryAssigned = true;
      listEl.append(
        buildSetupRow(data, step, {
          dismissed,
          allowSkip: true,
          optionalStyle: false,
          usePrimaryCta: usePrimary,
        }),
      );
    }

    show(listEl, true);
  }

  async function loadOppsett(company: Company, force = false): Promise<void> {
    if (!canInCompany(company, 'ledger:read')) {
      oppsettLoadSeq += 1;
      latestOppsett = null;
      const tabCount = el<HTMLElement>('#tab-oppsett-count');
      tabCount.textContent = '';
      show(tabCount, false);
      showSetupSteps([]);
      show(el('#oppsett-fremdrift'), false);
      show(el('#oppsett-bar-wrap'), false);
      show(el('#oppsett-les'), false);
      show(el('#oppsett-ferdig'), false);
      const listEl = el<HTMLOListElement>('#oppsett-liste');
      listEl.replaceChildren();
      show(listEl, false);
      const advWrap = document.querySelector<HTMLElement>('#oppsett-avansert');
      const advList = document.querySelector<HTMLOListElement>('#oppsett-avansert-liste');
      if (advList !== null) advList.replaceChildren();
      if (advWrap !== null) show(advWrap, false);
      return;
    }
    if (!force && latestOppsett !== null && latestOppsett.company_id === company.id) return;
    const seq = ++oppsettLoadSeq;
    const targetCompanyId = company.id;
    try {
      const data = await getCompanySetup(targetCompanyId);
      if (seq !== oppsettLoadSeq || ctx.state.selskap === null || ctx.state.selskap.id !== targetCompanyId) return;
      renderOppsett(data);
    } catch (error) {
      if (seq !== oppsettLoadSeq || ctx.state.selskap === null || ctx.state.selskap.id !== targetCompanyId) return;
      setStatus(
        el<HTMLParagraphElement>('#oppsett-status'),
        error instanceof ApiError
          ? error.message
          : 'Vi fikk ikke hentet oppsettsstatus for selskapet.',
      );
    }
  }

  return {
    loadOppsett,
  };
}
