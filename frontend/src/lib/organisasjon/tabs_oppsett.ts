/**
 * Tabs visibility, sub-anchor scrolling, instant settings search, and Oppsett wiring.
 */

import { el, show } from '../dom';
import { isKiAvailable } from '../features';
import {
  filterOrgSettings,
  type OrgFocusTarget,
  type OrgSearchMatch,
  type OrgSearchVisibility,
  type OrgTab,
  parseOrgFocusParam,
  subAnchorIdForOrgHash,
  tabForOrgHash,
} from '../orgsearch';
import { canInCompany, isTestCompany, safeNext } from '../session';
import { applyOrgFocus, buildOrgUrl, clearOrgFocus } from './focus';
import { createOppsettChecklist } from './oppsett';
import { type OrgContext } from './state';

/** Filter search results against runtime company visibility (test companies, agent key access). */
export function filterVisibleOrgSearchMatches(
  matches: readonly OrgSearchMatch[],
  options: { isTest: boolean; canSeeAgents: boolean },
): OrgSearchMatch[] {
  return matches.filter((match) => {
    if (options.isTest) {
      if (match.item.tab === 'tilkoblinger') return false;
      if (match.item.anchorId === 'register' || match.item.anchorId === 'datadeling') return false;
    }
    if (!options.canSeeAgents && match.item.id === 'agenter') return false;
    return true;
  });
}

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
      let cur: Element | null = target;
      while (cur !== null) {
        if (cur instanceof HTMLDetailsElement && !cur.hidden) {
          cur.open = true;
        }
        cur = cur.parentElement;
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
      void oppsett.loadOppsett(ctx.state.selskap, true);
    }
    if (tab === 'tilpasning' && ctx.state.selskap !== null) {
      void ctx.actions.loadTilpasningExtras(ctx.state.selskap);
    }
    if (tab === 'tilkoblinger' && ctx.state.selskap !== null && !isTestCompany(ctx.state.selskap)) {
      void ctx.actions.loadCommerceConnectors(ctx.state.selskap);
    }
    if (tab !== 'tilgang' || options.updateHash === true) clearOrgFocus();
    if (options.updateHash === true) {
      const nextUrl = buildOrgUrl(`#${ctx.state.activeOrgTab}`, null);
      if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== nextUrl) {
        window.history.replaceState(null, '', nextUrl);
      }
    }
    if (options.focusTab === true) {
      orgTabLinks.find((link) => link.dataset.orgTab === ctx.state.activeOrgTab)?.focus();
    }
  }

  async function jumpToOrgAnchor(
    rawHash: string,
    options: { openDetailsId?: string; highlight?: boolean; focus?: OrgFocusTarget | null } = {},
  ): Promise<void> {
    const nextTab = tabForOrgHash(rawHash);
    if (nextTab === null) return;
    if (nextTab === 'tilkoblinger' && isTestCompany(ctx.state.selskap)) return;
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

  const oppsett = createOppsettChecklist(ctx, jumpToOrgAnchor);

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
      if (match.item.tab === 'tilkoblinger' && isTestCompany(ctx.state.selskap)) return;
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
        if (match.item.tab === 'tilkoblinger' && ctx.state.selskap !== null) {
          await ctx.actions.loadCommerceConnectors(ctx.state.selskap);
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

      const canSeeAgents =
        canInCompany(ctx.state.selskap, 'agent_key:create') || ctx.mayManage();
      matches = filterVisibleOrgSearchMatches(
        filterOrgSettings(query, currentOrgSearchVisibility()),
        { isTest: isTestCompany(ctx.state.selskap), canSeeAgents },
      );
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

  return {
    syncOrgTabs,
    setActiveOrgTab,
    scrollToOrgSubAnchor,
    jumpToOrgAnchor,
    wireOrgTabs,
    wireOrgSearch,
    loadOppsett: oppsett.loadOppsett,
  };
}
