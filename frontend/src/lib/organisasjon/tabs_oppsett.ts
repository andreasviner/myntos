/**
 * Tabs visibility, sub-anchor scrolling, instant settings search, and Oppsett checklist.
 */

import { ApiError, type Company, type CompanySetupStatus, type CompanySetupStep, getCompanySetup } from '../api';
import { showSetupSteps } from '../company';
import { clearStatus, el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import { filterOrgSettings, type OrgFocusTarget, type OrgSearchMatch, type OrgSearchVisibility, type OrgTab, parseOrgFocusParam, subAnchorIdForOrgHash, tabForOrgHash } from '../orgsearch';
import { isTestCompany, safeNext } from '../session';
import { dismissSetupStep, orderSetupSteps, readDismissedSetupSteps, restoreSetupStep, setupBadge } from '../setup';
import { applyOrgFocus, buildOrgUrl, clearOrgFocus } from './focus';
import { type OrgContext } from './state';

export function createTabsOppsett(ctx: OrgContext) {
  const orgTabLinks = Array.from(document.querySelectorAll<HTMLAnchorElement>('[data-org-tab]'));

  function syncOrgTabs(): void {
    const hasSelskap = ctx.state.selskap !== null;
    const isTest = isTestCompany(ctx.state.selskap);
    const hasOrgnr = ctx.state.selskap !== null && ctx.state.selskap.orgnr !== null;
    show(el('#org-bar'), hasSelskap);
    if (!hasSelskap) show(el('#org-search-panel'), false);

    const showKi = isKiAvailable();
    const showTilkoblingerTab = hasSelskap && !isTest;
    show(el('#tab-tilkoblinger'), showTilkoblingerTab);

    if (ctx.state.activeOrgTab === 'tilkoblinger' && !showTilkoblingerTab) ctx.state.activeOrgTab = 'selskap';

    for (const link of orgTabLinks) {
      const isSelected = link.dataset.orgTab === ctx.state.activeOrgTab;
      link.setAttribute('aria-selected', String(isSelected));
      link.tabIndex = isSelected ? 0 : -1;
    }

    show(el('#oppsett'), hasSelskap && ctx.state.activeOrgTab === 'oppsett');
    show(el('#selskap'), hasSelskap && ctx.state.activeOrgTab === 'selskap');
    show(el('#register'), hasSelskap && ctx.state.activeOrgTab === 'selskap' && hasOrgnr && !isTest);
    show(el('#datadeling'), hasSelskap && ctx.state.activeOrgTab === 'selskap' && !isTest);
    show(
      el('#slett-selskap'),
      hasSelskap && ctx.state.activeOrgTab === 'selskap' && ctx.state.slettSelskapTilgjengelig,
    );

    show(el('#tilpasning'), hasSelskap && ctx.state.activeOrgTab === 'tilpasning');
    const showTilpasningKi = hasSelskap && ctx.state.activeOrgTab === 'tilpasning' && showKi;
    const showTilpasningLandbruk = hasSelskap && ctx.state.activeOrgTab === 'tilpasning' && hasOrgnr;
    show(el('#tilpasning-tillegg'), showTilpasningKi || showTilpasningLandbruk);
    show(el('#ki'), showTilpasningKi);
    show(el('#landbruk'), showTilpasningLandbruk);

    show(el('#tilgang'), hasSelskap && ctx.state.activeOrgTab === 'tilgang');
    show(
      el('#integrasjoner'),
      hasSelskap && ctx.state.activeOrgTab === 'tilgang' && ctx.state.integrasjonerTilgjengelig,
    );

    const tilkoblingerVisible =
      hasSelskap && ctx.state.activeOrgTab === 'tilkoblinger' && !isTest;
    const anyCoreVisible =
      ctx.state.altinnTilgjengelig ||
      ctx.state.efakturaTilgjengelig ||
      ctx.state.bankTilgjengelig ||
      showKi;
    show(el('#tilkoblinger'), tilkoblingerVisible);
    show(el('#tilkoblinger-grunnleggende'), tilkoblingerVisible && anyCoreVisible);
    show(el('#altinn'), tilkoblingerVisible && ctx.state.altinnTilgjengelig);
    show(el('#efaktura'), tilkoblingerVisible && ctx.state.efakturaTilgjengelig);
    show(el('#bankintegrasjon'), tilkoblingerVisible && ctx.state.bankTilgjengelig);
    show(el('#ki-epost'), tilkoblingerVisible && showKi && !isTest);
    show(el('#tredjepart'), tilkoblingerVisible);
  }

  let searchHitTimer: number | undefined;

  function pulseOrgTarget(target: HTMLElement): void {
    window.clearTimeout(searchHitTimer);
    document.querySelectorAll('.org-search-hit').forEach((node) => {
      node.classList.remove('org-search-hit');
    });
    void target.offsetWidth;
    target.classList.add('org-search-hit');
    searchHitTimer = window.setTimeout(() => {
      target.classList.remove('org-search-hit');
    }, 1300);
  }

  function scrollToOrgSubAnchor(
    rawHash: string,
    options: { instant?: boolean; openDetailsId?: string; highlight?: boolean } = {},
  ): void {
    const rawKey = rawHash.replace(/^#/, '').toLowerCase();
    const key = subAnchorIdForOrgHash(rawHash);
    if (key === null) {
      if (options.highlight === true) {
        const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        window.scrollTo({ top: 0, behavior: options.instant || reduced ? 'auto' : 'smooth' });
      }
      return;
    }

    if (key === 'bank-fee-panel') {
      const bankSection = document.getElementById('bankintegrasjon');
      const advanced = document.getElementById('bank-avansert');
      if (bankSection !== null && !bankSection.hidden) {
        if (bankSection instanceof HTMLDetailsElement) {
          bankSection.open = true;
        }
        if (advanced instanceof HTMLDetailsElement) {
          advanced.open = true;
          for (const panel of advanced.querySelectorAll<HTMLDetailsElement>('.org-bank-section')) {
            panel.open = panel.id === 'bank-fee-panel' && !panel.hidden;
          }
        }
      }
    }

    const detailsToOpen =
      options.openDetailsId ?? (rawKey === 'logo-layout' ? 'utseende' : undefined);
    if (detailsToOpen !== undefined) {
      const detailsEl = document.getElementById(detailsToOpen);
      if (detailsEl instanceof HTMLDetailsElement && !detailsEl.hidden) {
        detailsEl.open = true;
      }
    }

    const target = document.getElementById(key);
    if (target !== null && !target.hidden) {
      if (target instanceof HTMLDetailsElement) {
        target.open = true;
      } else {
        const ancestorDetails = target.closest('details');
        if (ancestorDetails instanceof HTMLDetailsElement && !ancestorDetails.hidden) {
          ancestorDetails.open = true;
        }
      }
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      target.scrollIntoView({
        behavior: options.instant || reduced ? 'auto' : 'smooth',
        block: 'start',
      });
      if (options.highlight === true) {
        pulseOrgTarget(target);
      }
    }
  }

  function setActiveOrgTab(
    tab: OrgTab,
    options: { updateHash?: boolean; focusTab?: boolean } = {},
  ): void {
    ctx.state.activeOrgTab = tab;
    syncOrgTabs();
    if (tab === 'oppsett' && ctx.state.selskap !== null) {
      void loadOppsett(ctx.state.selskap, true);
    }
    if (tab === 'tilpasning' && ctx.state.selskap !== null) {
      void ctx.actions.loadTilpasningExtras(ctx.state.selskap);
    }
    if (tab === 'tilkoblinger' && ctx.state.selskap !== null) {
      void ctx.actions.loadCommerceConnectors(ctx.state.selskap);
    }
    if (tab !== 'tilgang' || options.updateHash === true) clearOrgFocus();
    if (options.updateHash === true) {
      const nextUrl = buildOrgUrl(`#${tab}`, null);
      if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== nextUrl) {
        window.history.replaceState(null, '', nextUrl);
      }
    }
    if (options.focusTab === true) {
      orgTabLinks.find((link) => link.dataset.orgTab === tab)?.focus();
    }
  }

  async function jumpToOrgAnchor(
    rawHash: string,
    options: { openDetailsId?: string; highlight?: boolean; focus?: OrgFocusTarget | null } = {},
  ): Promise<void> {
    const nextTab = tabForOrgHash(rawHash);
    if (nextTab === null) return;
    const focusTarget = options.focus ?? null;
    setActiveOrgTab(nextTab, { updateHash: false });
    const cleanHash = rawHash.startsWith('#') ? rawHash : `#${rawHash}`;
    window.history.replaceState(null, '', buildOrgUrl(cleanHash, focusTarget));
    if (nextTab === 'tilpasning' && ctx.state.selskap !== null) {
      await ctx.actions.loadTilpasningExtras(ctx.state.selskap);
    }
    if (nextTab === 'tilkoblinger' && ctx.state.selskap !== null) {
      await ctx.actions.loadCommerceConnectors(ctx.state.selskap);
    }
    if (focusTarget !== null) {
      applyOrgFocus(focusTarget, { instant: false });
      return;
    }
    clearOrgFocus();
    scrollToOrgSubAnchor(cleanHash, options);
  }

  function wireOrgTabs(): void {
    for (const link of orgTabLinks) {
      link.addEventListener('click', (event) => {
        // La midtklikk / Ctrl+klikk åpne lenken i ny fane som vanlig.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
          return;
        }
        event.preventDefault();
        const tab = link.dataset.orgTab as OrgTab | undefined;
        if (tab !== undefined) setActiveOrgTab(tab, { updateHash: true });
      });

      link.addEventListener('keydown', (event) => {
        const visible = orgTabLinks.filter((item) => !item.hidden);
        const index = visible.indexOf(link);
        if (index === -1) return;
        let nextIndex: number | null = null;
        if (event.key === 'ArrowRight') nextIndex = (index + 1) % visible.length;
        else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + visible.length) % visible.length;
        else if (event.key === 'Home') nextIndex = 0;
        else if (event.key === 'End') nextIndex = visible.length - 1;
        if (nextIndex === null) return;
        event.preventDefault();
        const targetTab = visible[nextIndex]?.dataset.orgTab as OrgTab | undefined;
        if (targetTab !== undefined) setActiveOrgTab(targetTab, { updateHash: true, focusTab: true });
      });
    }

    for (const jump of document.querySelectorAll<HTMLAnchorElement>('[data-org-jump]')) {
      jump.addEventListener('click', (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
          return;
        }
        const targetHash = jump.dataset.orgJump;
        if (!targetHash) return;
        event.preventDefault();
        const focus = jump.dataset.orgFocus === 'ki-invite' ? 'ki-invite' : null;
        void jumpToOrgAnchor(targetHash, { highlight: true, focus });
      });
    }

    window.addEventListener('hashchange', () => {
      const next = tabForOrgHash(window.location.hash);
      if (next === null) return;
      setActiveOrgTab(next);
      const focus = parseOrgFocusParam(window.location.search);
      if (next === 'tilgang' && focus === 'ki-invite') {
        applyOrgFocus(focus, { instant: false });
        return;
      }
      clearOrgFocus();
      scrollToOrgSubAnchor(window.location.hash);
    });
  }

  function currentOrgSearchVisibility(): OrgSearchVisibility {
    return {
      hasOrgnr: ctx.state.selskap !== null && ctx.state.selskap.orgnr !== null,
      kiAvailable: isKiAvailable(),
      altinnAvailable: ctx.state.altinnTilgjengelig,
      efakturaAvailable: ctx.state.efakturaTilgjengelig,
      bankAvailable: ctx.state.bankTilgjengelig,
      canDeleteCompany: ctx.state.slettSelskapTilgjengelig,
      canManageIntegrations: ctx.state.integrasjonerTilgjengelig,
    };
  }

  function wireOrgSearch(): void {
    const input = el<HTMLInputElement>('#org-search-input');
    const clearBtn = el<HTMLButtonElement>('#org-search-clear');
    const panel = el<HTMLDivElement>('#org-search-panel');
    const resultsList = el<HTMLUListElement>('#org-search-results');
    const emptyMsg = el<HTMLParagraphElement>('#org-search-empty');
    const orgBar = el<HTMLDivElement>('#org-bar');

    let matches: OrgSearchMatch[] = [];
    let activeIdx = -1;

    const closePanel = (): void => {
      show(panel, false);
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      activeIdx = -1;
    };

    const syncActiveOption = (): void => {
      const options = [...resultsList.querySelectorAll<HTMLElement>('[role="option"]')];
      options.forEach((node, idx) => {
        const selected = idx === activeIdx;
        node.setAttribute('aria-selected', String(selected));
        if (selected) {
          input.setAttribute('aria-activedescendant', node.id);
          node.scrollIntoView({ block: 'nearest' });
        }
      });
      if (activeIdx < 0 || activeIdx >= options.length) {
        input.removeAttribute('aria-activedescendant');
      }
    };

    const activateMatch = (match: OrgSearchMatch): void => {
      input.value = '';
      show(clearBtn, false);
      closePanel();
      if (match.isExternal && match.item.href) {
        window.location.assign(safeNext(match.item.href));
        return;
      }
      if (match.item.tab === null) return;
      const hashTarget = `#${match.item.anchorId ?? match.item.tab}`;
      const needsInviteFocus =
        match.item.id === 'agenter' && document.getElementById('agenter')?.hidden === true;
      void (async () => {
        setActiveOrgTab(match.item.tab!, { updateHash: false });
        window.history.replaceState(
          null,
          '',
          buildOrgUrl(needsInviteFocus ? '#tilgang' : hashTarget, needsInviteFocus ? 'ki-invite' : null),
        );
        if (match.item.tab === 'tilpasning' && ctx.state.selskap !== null) {
          await ctx.actions.loadTilpasningExtras(ctx.state.selskap);
        }
        if (needsInviteFocus) {
          applyOrgFocus('ki-invite', { instant: false });
          return;
        }
        clearOrgFocus();
        scrollToOrgSubAnchor(hashTarget, {
          openDetailsId: match.item.openDetailsId,
          highlight: true,
        });
      })();
    };

    const renderMatches = (): void => {
      const query = input.value;
      const hasQuery = query.trim() !== '';
      show(clearBtn, hasQuery);
      if (!hasQuery) {
        matches = [];
        resultsList.replaceChildren();
        closePanel();
        return;
      }

      matches = filterOrgSettings(query, currentOrgSearchVisibility());
      resultsList.replaceChildren();
      activeIdx = matches.length > 0 ? 0 : -1;

      matches.forEach((match, idx) => {
        const li = document.createElement('li');
        li.setAttribute('role', 'presentation');

        const control: HTMLButtonElement | HTMLAnchorElement =
          match.isExternal && match.item.href
            ? document.createElement('a')
            : document.createElement('button');
        control.id = `org-search-opt-${idx}`;
        control.className = 'org-search-option';
        control.setAttribute('role', 'option');
        control.setAttribute('aria-selected', String(idx === activeIdx));

        if (control instanceof HTMLAnchorElement && match.item.href) {
          control.href = safeNext(match.item.href);
        } else if (control instanceof HTMLButtonElement) {
          control.type = 'button';
          control.addEventListener('click', () => activateMatch(match));
        }

        const titleSpan = document.createElement('span');
        titleSpan.className = 'org-search-option-title';
        titleSpan.dataset.noTranslate = 'true';
        titleSpan.textContent = match.title;

        const badgeSpan = document.createElement('span');
        badgeSpan.className = 'org-search-option-badge';
        badgeSpan.dataset.noTranslate = 'true';
        badgeSpan.textContent = match.badge;

        const subSpan = document.createElement('span');
        subSpan.className = 'org-search-option-sub';
        subSpan.dataset.noTranslate = 'true';
        subSpan.textContent = match.subtitle;

        control.append(titleSpan, badgeSpan, subSpan);
        li.append(control);
        resultsList.append(li);
      });

      show(resultsList, matches.length > 0);
      show(emptyMsg, matches.length === 0);
      show(panel, true);
      input.setAttribute('aria-expanded', 'true');
      syncActiveOption();
    };

    input.addEventListener('input', renderMatches);
    input.addEventListener('focus', () => {
      if (input.value.trim() !== '') renderMatches();
    });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        if (input.value !== '' || !panel.hidden) {
          event.preventDefault();
          input.value = '';
          show(clearBtn, false);
          closePanel();
        }
        return;
      }
      if (matches.length === 0) return;
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        activeIdx = (activeIdx + 1) % matches.length;
        syncActiveOption();
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        activeIdx = (activeIdx - 1 + matches.length) % matches.length;
        syncActiveOption();
      } else if (event.key === 'Enter') {
        const chosen = matches[activeIdx >= 0 ? activeIdx : 0];
        if (chosen !== undefined) {
          event.preventDefault();
          activateMatch(chosen);
        }
      }
    });

    clearBtn.addEventListener('click', () => {
      input.value = '';
      show(clearBtn, false);
      closePanel();
      input.focus();
    });

    document.addEventListener('click', (event) => {
      const target = event.target as Node | null;
      if (target === null) return;
      if (!orgBar.contains(target) && !panel.contains(target)) {
        closePanel();
      }
    });
  }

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
    syncOrgTabs,
    setActiveOrgTab,
    scrollToOrgSubAnchor,
    jumpToOrgAnchor,
    wireOrgTabs,
    wireOrgSearch,
    loadOppsett,
  };
}
