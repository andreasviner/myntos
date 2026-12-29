/**
 * DOM renderers for the `/kontohjelp/` lookup tables, scenario cards, glossary,
 * company badges, and instant hits panel.
 */

import type {
  Company,
  KontohjelpAccount,
  KontohjelpGlossaryTerm,
  KontohjelpScenario,
} from '../api';
import { show } from '../dom';
import { t } from '../i18n';
import { appPathLabel, appliesToLabel, taxDeductibleLabel } from '../kontohjelp';
import { safeNext } from '../session';

const ACCOUNT_TYPE_LABELS: Record<string, string> = {
  eiendel: 'Eiendel',
  gjeld: 'Gjeld',
  egenkapital: 'Egenkapital',
  inntekt: 'Inntekt',
  kostnad: 'Kostnad',
};

const copyTimers = new WeakMap<HTMLButtonElement, number>();

export async function copyAccountNumber(
  accountNumber: string,
  button: HTMLButtonElement,
): Promise<void> {
  try {
    await navigator.clipboard.writeText(accountNumber);
    const original = button.dataset.originalLabel ?? (button.textContent ?? accountNumber);
    button.dataset.originalLabel = original;
    const prevTimer = copyTimers.get(button);
    if (prevTimer !== undefined) window.clearTimeout(prevTimer);
    button.textContent = t(`Kopiert ${accountNumber}`, `Copied ${accountNumber}`);
    button.dataset.copied = 'true';
    const timer = window.setTimeout(() => {
      button.textContent = button.dataset.originalLabel ?? accountNumber;
      delete button.dataset.copied;
      copyTimers.delete(button);
    }, 1400);
    copyTimers.set(button, timer);
  } catch {
    // Clipboard unavailable in restricted context.
  }
}

export function renderCompanyBadges(
  companyBadgesEl: HTMLElement,
  company: Company,
  activeAccounts?: number,
): void {
  companyBadgesEl.replaceChildren();
  if (company.organisation_form !== null) {
    const formBadge = document.createElement('span');
    formBadge.className = 'hjelp-merke hjelp-merke-form';
    formBadge.textContent = company.organisation_form;
    companyBadgesEl.append(formBadge);
  }
  const vatBadge = document.createElement('span');
  vatBadge.className = company.vat_registered
    ? 'hjelp-merke hjelp-merke-ja'
    : 'hjelp-merke hjelp-merke-delvis';
  vatBadge.textContent = company.vat_registered ? 'MVA-registrert' : 'Ikke mva-registrert';
  companyBadgesEl.append(vatBadge);
  if (activeAccounts !== undefined) {
    const countBadge = document.createElement('span');
    countBadge.className = 'hjelp-merke hjelp-merke-form';
    countBadge.textContent = `${activeAccounts} kontoer`;
    companyBadgesEl.append(countBadge);
  }
}

export function buildScenarioCard(scenario: KontohjelpScenario): HTMLElement {
  const card = document.createElement('article');
  card.className = 'card kh-scenario-card';

  const top = document.createElement('div');
  top.className = 'kh-scenario-top';
  const heading = document.createElement('h3');
  heading.className = 'kh-scenario-title';
  heading.textContent = scenario.title;

  const copyBtn = document.createElement('button');
  copyBtn.type = 'button';
  copyBtn.className = 'hjelp-konto-knapp';
  copyBtn.textContent = scenario.recommended_account;
  copyBtn.title = `Kopier kontonummer ${scenario.recommended_account}`;
  copyBtn.addEventListener('click', () => {
    void copyAccountNumber(scenario.recommended_account, copyBtn);
  });
  top.append(heading, copyBtn);

  const accLine = document.createElement('p');
  accLine.className = 'kh-scenario-account';
  accLine.textContent = `${scenario.recommended_account} ${scenario.recommended_account_name}`;

  const summary = document.createElement('p');
  summary.className = 'kh-scenario-summary';
  summary.textContent = scenario.summary;

  const vat = document.createElement('p');
  vat.className = 'kh-scenario-vat';
  const vatStrong = document.createElement('strong');
  vatStrong.textContent = 'MVA: ';
  vat.append(vatStrong, document.createTextNode(scenario.vat_rule));

  card.append(top, accLine, summary, vat);

  if (scenario.vat_note_for_company !== null) {
    const note = document.createElement('p');
    note.className = 'hjelp-kort-obs';
    note.textContent = scenario.vat_note_for_company;
    card.append(note);
  }

  if (scenario.alternative_accounts.length > 0) {
    const altWrap = document.createElement('div');
    altWrap.className = 'kh-alt-accounts';
    const altLabel = document.createElement('span');
    altLabel.className = 'kh-alt-label';
    altLabel.textContent = 'Alternativer:';
    altWrap.append(altLabel);
    for (const alt of scenario.alternative_accounts) {
      const altBtn = document.createElement('button');
      altBtn.type = 'button';
      altBtn.className = 'kh-alt-pill';
      altBtn.textContent = `${alt.number} ${alt.description}`;
      altBtn.title = `Kopier ${alt.number}`;
      altBtn.addEventListener('click', () => {
        void copyAccountNumber(alt.number, altBtn);
      });
      altWrap.append(altBtn);
    }
    card.append(altWrap);
  }

  const badges = document.createElement('div');
  badges.className = 'hjelp-kort-merker';

  const ded = document.createElement('span');
  ded.className = `hjelp-merke hjelp-merke-${scenario.tax_deductible}`;
  ded.textContent = taxDeductibleLabel(scenario.tax_deductible);
  badges.append(ded);

  const form = document.createElement('span');
  form.className = 'hjelp-merke hjelp-merke-form';
  form.textContent = appliesToLabel(scenario.applies_to);
  badges.append(form);

  if (scenario.in_company_chart === true) {
    const active = document.createElement('span');
    active.className = 'hjelp-merke hjelp-merke-ja';
    active.textContent = 'Aktiv i din kontoplan';
    badges.append(active);
  } else if (scenario.in_company_chart === false) {
    const missing = document.createElement('a');
    missing.href = '/kontoplan/';
    missing.className = 'hjelp-merke hjelp-merke-delvis kh-merke-lenke';
    missing.textContent = 'Legg til på Kontoplan →';
    badges.append(missing);
  }

  card.append(badges);

  const foot = document.createElement('div');
  foot.className = 'hjelp-kort-bunn';
  const ref = document.createElement('span');
  ref.className = 'hjelp-kort-lov';
  ref.textContent = scenario.legal_ref;

  const link = document.createElement('a');
  link.className = 'hjelp-kort-lenke';
  link.href = safeNext(scenario.app_path);
  link.textContent = `${appPathLabel(scenario.app_path)} →`;

  foot.append(ref, link);
  card.append(foot);

  return card;
}

export function renderScenarios(
  els: {
    countScenario: HTMLElement;
    scenarioList: HTMLElement;
    scenarioMoreWrap: HTMLElement;
    scenarioMoreBtn: HTMLButtonElement;
  },
  scenarios: readonly KontohjelpScenario[],
  options: { filtering: boolean; showAllScenarios: boolean },
): void {
  els.countScenario.textContent = scenarios.length > 0 ? String(scenarios.length) : '';
  els.scenarioList.replaceChildren();
  if (scenarios.length === 0) {
    show(els.scenarioMoreWrap, false);
    const empty = document.createElement('p');
    empty.className = 'kh-empty';
    empty.textContent =
      'Ingen bokføringssituasjoner matchet søket. Prøv et kortere ord eller se Kontoplan (NS 4102).';
    els.scenarioList.append(empty);
    return;
  }

  const limit = options.showAllScenarios || options.filtering ? scenarios.length : 6;
  for (const scenario of scenarios.slice(0, limit)) {
    els.scenarioList.append(buildScenarioCard(scenario));
  }
  const remaining = scenarios.length - limit;
  show(els.scenarioMoreWrap, remaining > 0);
  if (remaining > 0) {
    els.scenarioMoreBtn.textContent = `Vis alle ${scenarios.length} situasjoner`;
  }
}

export function renderAccounts(
  els: { countKonto: HTMLElement; accountList: HTMLElement },
  accounts: readonly KontohjelpAccount[],
  selectedAccountClass: string,
): void {
  const filtered =
    selectedAccountClass === ''
      ? accounts
      : accounts.filter((acc) => acc.number.startsWith(selectedAccountClass));
  els.countKonto.textContent = accounts.length > 0 ? String(accounts.length) : '';
  els.accountList.replaceChildren();

  if (filtered.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'kh-empty';
    empty.textContent = 'Ingen kontoer matchet filteret.';
    els.accountList.append(empty);
    return;
  }

  const tableWrap = document.createElement('div');
  tableWrap.className = 'table-scroll card kh-account-card';
  const table = document.createElement('table');
  table.className = 'data kh-account-table';

  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const col of ['Konto', 'Beskrivelse', 'Type', 'Status']) {
    const th = document.createElement('th');
    th.textContent = col;
    headRow.append(th);
  }
  thead.append(headRow);
  table.append(thead);

  const tbody = document.createElement('tbody');
  for (const acc of filtered) {
    const tr = document.createElement('tr');

    const tdNum = document.createElement('td');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'hjelp-konto-knapp';
    btn.textContent = acc.number;
    btn.title = `Kopier ${acc.number}`;
    btn.addEventListener('click', () => {
      void copyAccountNumber(acc.number, btn);
    });
    tdNum.append(btn);

    const tdDesc = document.createElement('td');
    const strong = document.createElement('strong');
    strong.textContent = acc.description;
    const cls = document.createElement('div');
    cls.className = 'kh-acc-class';
    cls.textContent = acc.account_class;
    tdDesc.append(strong, cls);

    const tdType = document.createElement('td');
    tdType.textContent = ACCOUNT_TYPE_LABELS[acc.account_type] ?? acc.account_type;

    const tdStatus = document.createElement('td');
    const badge = document.createElement('span');
    if (acc.in_company_chart) {
      if (!acc.is_active) {
        badge.className = 'hjelp-merke hjelp-merke-nei';
        badge.textContent = 'Deaktivert';
      } else if (acc.is_custom) {
        badge.className = 'hjelp-merke hjelp-merke-ja';
        badge.textContent = 'Egen konto';
      } else {
        badge.className = 'hjelp-merke hjelp-merke-ja';
        badge.textContent = 'Aktiv';
      }
    } else {
      badge.className = 'hjelp-merke hjelp-merke-form';
      badge.textContent = acc.is_standard_seed ? 'Standardkonto' : 'NS 4102';
    }
    tdStatus.append(badge);

    tr.append(tdNum, tdDesc, tdType, tdStatus);
    tbody.append(tr);
  }
  table.append(tbody);
  tableWrap.append(table);
  els.accountList.append(tableWrap);
}

export function renderGlossary(
  els: { countOrdbok: HTMLElement; glossaryList: HTMLElement },
  terms: readonly KontohjelpGlossaryTerm[],
): void {
  els.countOrdbok.textContent = terms.length > 0 ? String(terms.length) : '';
  els.glossaryList.replaceChildren();
  if (terms.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'kh-empty';
    empty.textContent = 'Ingen begreper i regnskapsordboken matchet søket.';
    els.glossaryList.append(empty);
    return;
  }

  for (const term of terms) {
    const card = document.createElement('article');
    card.className = 'card kh-glossary-card';

    const h3 = document.createElement('h3');
    h3.className = 'kh-glossary-term';
    h3.textContent = term.term;

    const def = document.createElement('p');
    def.className = 'kh-glossary-def';
    def.textContent = term.short_definition;

    const ex = document.createElement('p');
    ex.className = 'kh-glossary-example';
    const strong = document.createElement('strong');
    strong.textContent = 'Eksempel: ';
    ex.append(strong, document.createTextNode(term.example));

    const link = document.createElement('a');
    link.className = 'hjelp-kort-lenke';
    link.href = safeNext(term.related_path);
    link.textContent = `${appPathLabel(term.related_path)} →`;

    card.append(h3, def, ex, link);
    els.glossaryList.append(card);
  }
}

export function renderInstantHits(
  els: {
    instantSection: HTMLElement;
    instantHits: HTMLElement;
    statusEl: HTMLElement;
    clearBtn: HTMLButtonElement;
    articlesList: HTMLElement;
  },
  query: string,
  scenarios: readonly KontohjelpScenario[],
  accounts: readonly KontohjelpAccount[],
  options: {
    hasActiveTab: boolean;
    canUseLiveKi: boolean;
    onOpenArticle: (url: string, title: string) => void;
  },
): void {
  const trimmed = query.trim();
  if (trimmed === '' || options.hasActiveTab) {
    show(els.instantSection, false);
    return;
  }

  els.instantHits.replaceChildren();
  const topScenarios = scenarios.slice(0, 3);
  const topAccounts = topScenarios.length === 0 ? accounts.slice(0, 4) : [];

  const tokens = trimmed.toLowerCase().split(/\s+/).filter(Boolean);
  const matchedArticles: { url: string; title: string }[] = [];
  for (const link of els.articlesList.querySelectorAll<HTMLAnchorElement>('[data-open-article]')) {
    const hay = link.dataset.articleSearch ?? '';
    if (tokens.every((tok) => hay.includes(tok))) {
      matchedArticles.push({
        url: link.dataset.openArticle ?? link.href,
        title: link.dataset.articleTitle ?? link.textContent ?? '',
      });
      if (matchedArticles.length >= 4) break;
    }
  }

  const totalShown = topScenarios.length + topAccounts.length + matchedArticles.length;
  show(els.clearBtn, true);

  if (totalShown === 0) {
    els.statusEl.textContent = options.canUseLiveKi
      ? `Ingen direkte oppslag for «${trimmed}». Trykk «Spør» for å spørre Myntos KI.`
      : `Ingen direkte oppslag for «${trimmed}». Prøv et kortere søkeord.`;
    show(els.instantSection, true);
    return;
  }

  els.statusEl.textContent = `Hurtigtreff for «${trimmed}»`;
  show(els.instantSection, true);

  if (topScenarios.length > 0) {
    const grid = document.createElement('div');
    grid.className = 'kh-scenario-grid';
    for (const s of topScenarios) {
      grid.append(buildScenarioCard(s));
    }
    els.instantHits.append(grid);
  } else if (topAccounts.length > 0) {
    const list = document.createElement('div');
    list.className = 'kh-instant-accounts';
    for (const acc of topAccounts) {
      const row = document.createElement('div');
      row.className = 'hjelp-konto-rad';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hjelp-konto-knapp';
      btn.textContent = acc.number;
      btn.addEventListener('click', () => void copyAccountNumber(acc.number, btn));
      const info = document.createElement('div');
      info.className = 'hjelp-konto-info';
      const desc = document.createElement('span');
      desc.className = 'hjelp-konto-beskrivelse';
      desc.textContent = acc.description;
      const cls = document.createElement('span');
      cls.className = 'hjelp-konto-klasse';
      cls.textContent = acc.account_class;
      info.append(desc, cls);
      row.append(btn, info);
      list.append(row);
    }
    els.instantHits.append(list);
  }

  if (matchedArticles.length > 0) {
    const box = document.createElement('div');
    box.className = 'kh-instant-articles';
    const label = document.createElement('p');
    label.className = 'kh-instant-sublabel';
    label.textContent = 'Relevante hjelpeartikler';
    const row = document.createElement('div');
    row.className = 'kh-instant-article-pills';
    for (const art of matchedArticles) {
      const a = document.createElement('a');
      const safeArticleUrl = safeNext(art.url);
      a.className = 'kh-article-chip';
      a.href = safeArticleUrl;
      a.textContent = `${art.title} →`;
      a.addEventListener('click', (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        options.onOpenArticle(safeArticleUrl, art.title);
      });
      row.append(a);
    }
    box.append(label, row);
    els.instantHits.append(box);
  }
}
