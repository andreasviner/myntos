/**
 * Client-side interactions for the public homepage (`myntos.no/`).
 *
 * Strictly affects public-page controls (transparent header scroll state on
 * signed-out `/`, interactive invoice & local-AI previews, ChatGPT/Claude/Gemini
 * dark-mode tabs, and FAQ auto-open links). Leaves the signed-in dashboard
 * (`#dashboard`) untouched.
 */

import { initHomeInteractiveShowcase } from './home_interactive_showcase';
import { initLastCardGreeting } from './home_mynt_eyes';
import { initHomeShoebox } from './home_shoebox';
import { LANG_EVENT, t } from './i18n';

type AiHostKey = 'chatgpt' | 'claude' | 'gemini';

interface HostPreviewCopy {
  title: string;
  model: string;
  tool: string;
  reply: string;
  placeholder: string;
  chip: string;
  composerModel: string;
}

function getHostCopy(host: AiHostKey): HostPreviewCopy {
  if (host === 'claude') {
    return {
      title: t('Ubetalte fakturaer', 'Unpaid invoices'),
      model: '▾',
      tool: t('Hentet ubetalte fakturaer via Myntos MCP', 'Fetched unpaid invoices via Myntos MCP'),
      reply: t(
        'Du har to utestående fakturaer på til sammen 9 500 kr. Den eldste forfalt for fire dager siden.',
        'You have two outstanding invoices totalling NOK 9,500. The oldest became overdue four days ago.',
      ),
      placeholder: t('Svar Claude …', 'Reply to Claude …'),
      chip: 'Myntos MCP',
      composerModel: 'Claude ▾',
    };
  }
  if (host === 'gemini') {
    return {
      title: 'Gemini',
      model: '▾',
      tool: t('Koblet til @Myntos · 2 treff', 'Connected to @Myntos · 2 results'),
      reply: t(
        'Jeg fant 2 ubetalte fakturaer i Myntos (9 500 kr totalt). Her er oversikten:',
        'I found 2 unpaid invoices in Myntos (NOK 9,500 total). Here is the overview:',
      ),
      placeholder: t('Spør Gemini …', 'Ask Gemini …'),
      chip: '@Myntos',
      composerModel: '',
    };
  }
  return {
    title: 'ChatGPT',
    model: '▾',
    tool: t('Brukte Myntos · ubetalte_fakturaer', 'Used Myntos · unpaid_invoices'),
    reply: t(
      'Her er de ubetalte fakturaene dine akkurat nå:',
      'Here are your unpaid invoices right now:',
    ),
    placeholder: t('Spør ChatGPT om regnskapet ditt …', 'Ask ChatGPT about your books …'),
    chip: 'Myntos',
    composerModel: '',
  };
}

function openFaqTarget(targetId: string, scroll: boolean): void {
  const target = document.getElementById(targetId);
  if (target === null) return;
  const moreGroup = document.getElementById('faq-more-group');
  const wasCollapsedInMore =
    moreGroup instanceof HTMLDetailsElement && !moreGroup.open && moreGroup.contains(target);
  if (moreGroup instanceof HTMLDetailsElement && moreGroup.contains(target)) {
    moreGroup.open = true;
  }
  if (target instanceof HTMLDetailsElement) {
    target.open = true;
  }
  if (scroll || wasCollapsedInMore) {
    const behavior: ScrollBehavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      ? 'auto'
      : 'smooth';
    target.scrollIntoView({ behavior, block: 'center' });
    if (scroll) {
      const summary = target.querySelector<HTMLElement>('summary');
      summary?.focus({ preventScroll: true });
    }
  }
}

export function initHomePublic(): void {
  // 1. Transparent signed-out header that fades into a frosted sticky bar on scroll.
  const header = document.querySelector<HTMLElement>('header.site-header');
  if (header !== null && document.documentElement.dataset.homeTransparentHeader === 'true') {
    const syncHeader = (): void => {
      header.classList.toggle('is-scrolled', window.scrollY > 12);
    };
    syncHeader();
    window.addEventListener('scroll', syncHeader, { passive: true });
  }

  // 2. On phones the feedback button waits until the hero is scrolled past, so it
  //    never covers a link in the first screen (`home-hero.css`).
  const hero = document.querySelector<HTMLElement>("[data-home-section='public'] .hero-wrap");
  if (hero !== null) {
    new IntersectionObserver((entries) => {
      const past = entries.at(-1)?.isIntersecting === false;
      document.documentElement.toggleAttribute('data-home-past-hero', past);
    }).observe(hero);
  }

  // 3. Mynt looks out of the shoebox, and in the last card he looks up at the visitor.
  //    What he does in the hero is a script of its own, see `HomePublicHero.astro`.
  initHomeShoebox();
  initLastCardGreeting();

  // 4. Interactive invoice / EHF preview toggle.
  const invSendBtn = document.getElementById('inv-send-btn');
  const invSentPill = document.getElementById('inv-sent-pill');
  const invStatusSub = document.getElementById('inv-status-sub');
  const invCheckText = document.getElementById('inv-check-text');
  let invoiceSent = false;
  const paintInvoiceState = (): void => {
    if (invSendBtn === null || invSentPill === null) return;
    invSendBtn.hidden = invoiceSent;
    invSentPill.hidden = !invoiceSent;
    if (invStatusSub !== null) {
      invStatusSub.textContent = invoiceSent
        ? t('Sendt via Peppol EHF', 'Sent via Peppol EHF')
        : t('Klar til utsending', 'Ready to send');
    }
    if (invCheckText !== null) {
      invCheckText.textContent = invoiceSent
        ? t('Bokført automatisk på konto 3000', 'Booked automatically to account 3000')
        : t('Kontrollert etter norske fakturaregler', 'Checked against Norwegian invoice rules');
    }
  };
  if (invSendBtn !== null && invSentPill !== null) {
    invSendBtn.addEventListener('click', () => {
      invoiceSent = true;
      paintInvoiceState();
      invSentPill.focus();
    });
    invSentPill.addEventListener('click', () => {
      invoiceSent = false;
      paintInvoiceState();
      invSendBtn.focus();
    });
  }

  // 5. Interactive local AI voucher confirmation with mascot reaction.
  const kiConfirmBtn = document.getElementById('ki-confirm-btn');
  const kiConfirmedPill = document.getElementById('ki-confirmed-pill');
  const kiMascotDefault = document.getElementById('ki-convo-mascot-default');
  const kiMascotDone = document.getElementById('ki-convo-mascot-done');
  if (kiConfirmBtn !== null && kiConfirmedPill !== null) {
    const setBooked = (booked: boolean): void => {
      kiConfirmBtn.hidden = booked;
      kiConfirmedPill.hidden = !booked;
      if (kiMascotDefault !== null) kiMascotDefault.hidden = booked;
      if (kiMascotDone !== null) kiMascotDone.hidden = !booked;
    };
    kiConfirmBtn.addEventListener('click', () => {
      setBooked(true);
      kiConfirmedPill.focus();
    });
    kiConfirmedPill.addEventListener('click', () => {
      setBooked(false);
      kiConfirmBtn.focus();
    });
  }

  // 6. Dark-mode ChatGPT / Claude / Gemini simulator switcher.
  const surface = document.querySelector<HTMLElement>('[data-ai-preview]');
  const hostTabs = [...document.querySelectorAll<HTMLButtonElement>('[data-ai-host]')];
  let activeHost: AiHostKey = 'chatgpt';
  const paintHost = (host: AiHostKey): void => {
    if (surface === null) return;
    activeHost = host;
    const cfg = getHostCopy(host);
    surface.dataset.host = host;
    for (const tab of hostTabs) {
      const selected = tab.dataset.aiHost === host;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && tab.id !== '') {
        surface.setAttribute('aria-labelledby', tab.id);
      }
    }
    const titleEl = surface.querySelector<HTMLElement>('[data-sim-title]');
    const modelEl = surface.querySelector<HTMLElement>('[data-sim-model]');
    const toolEl = surface.querySelector<HTMLElement>('[data-sim-tool]');
    const replyEl = surface.querySelector<HTMLElement>('[data-ai-reply]');
    const placeholderEl = surface.querySelector<HTMLElement>('[data-sim-placeholder]');
    const chipEl = surface.querySelector<HTMLElement>('[data-sim-chip]');
    const composerModelEl = surface.querySelector<HTMLElement>('[data-sim-composer-model]');
    if (titleEl !== null) titleEl.textContent = cfg.title;
    if (modelEl !== null) modelEl.textContent = cfg.model;
    if (toolEl !== null) toolEl.textContent = cfg.tool;
    if (replyEl !== null) replyEl.textContent = cfg.reply;
    if (placeholderEl !== null) placeholderEl.textContent = cfg.placeholder;
    if (chipEl !== null) chipEl.textContent = cfg.chip;
    if (composerModelEl !== null) composerModelEl.textContent = cfg.composerModel;
  };
  if (surface !== null && hostTabs.length > 0) {
    const initialParam = new URLSearchParams(window.location.search).get('host');
    if (initialParam === 'claude' || initialParam === 'gemini' || initialParam === 'chatgpt') {
      paintHost(initialParam);
    }
    for (const tab of hostTabs) {
      tab.addEventListener('click', () => {
        const chosen = tab.dataset.aiHost;
        if (chosen === 'claude' || chosen === 'gemini' || chosen === 'chatgpt') {
          paintHost(chosen);
        }
      });
      tab.addEventListener('keydown', (event) => {
        const idx = hostTabs.indexOf(tab);
        let nextIdx: number | null = null;
        if (event.key === 'ArrowRight') nextIdx = (idx + 1) % hostTabs.length;
        else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + hostTabs.length) % hostTabs.length;
        else if (event.key === 'Home') nextIdx = 0;
        else if (event.key === 'End') nextIdx = hostTabs.length - 1;
        if (nextIdx === null) return;
        event.preventDefault();
        const nextTab = hostTabs[nextIdx];
        if (nextTab === undefined) return;
        nextTab.focus();
        const chosen = nextTab.dataset.aiHost;
        if (chosen === 'claude' || chosen === 'gemini' || chosen === 'chatgpt') {
          paintHost(chosen);
        }
      });
    }
  }

  // Keep dynamic labels in sync when the visitor toggles NO / EN.
  document.addEventListener(LANG_EVENT, () => {
    paintInvoiceState();
    if (surface !== null) paintHost(activeHost);
  });

  // 7. Interactive product showcase («Se Myntos i bruk.») right above the FAQ.
  initHomeInteractiveShowcase();

  // 8. Auto-open FAQ items (both top-level and inside #faq-more-group).
  for (const link of document.querySelectorAll<HTMLAnchorElement>('[data-open-faq]')) {
    link.addEventListener('click', (event) => {
      const targetId = link.dataset.openFaq;
      if (!targetId) return;
      if (document.getElementById(targetId) === null) return;
      event.preventDefault();
      openFaqTarget(targetId, true);
    });
  }

  // Also auto-open if arriving directly via /#faq-ki-personvern or /#faq-hva-koster.
  const openHashFaq = (): void => {
    const hashId = window.location.hash.slice(1);
    if (hashId.startsWith('faq-')) {
      openFaqTarget(hashId, false);
    }
  };
  openHashFaq();
  window.addEventListener('hashchange', openHashFaq);
}
