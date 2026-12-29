/**
 * Interactive page controller extracted from `crm.astro`.
 *
 * Manages the sales pipeline board, party contacts, follow-up activities,
 * live KPI summary, and write-permission gating via `canInCompany`.
 */

import {
  ApiError,
  listParties,
  listQuotes,
  type Company,
  type Party,
  type QuoteResponse,
} from './api';
import {
  createCrmActivity,
  createCrmContact,
  createCrmDeal,
  deleteCrmActivity,
  deleteCrmContact,
  deleteCrmDeal,
  getCrmPipelineSummary,
  listCrmActivities,
  listCrmContacts,
  listCrmDeals,
  updateCrmActivity,
  updateCrmDeal,
  type ActivityKind,
  type CrmActivity,
  type CrmDeal,
  type DealStage,
  type PartyContact,
  type PipelineSummary,
} from './api_erp';
import {
  createRequestSequence,
  refreshAfterWrite,
  refreshFailedNotice,
  refreshSafely,
  runLatest,
} from './async_guards';
import { currentCompany, loadCompanies } from './company';
import { el, setStatus, show } from './dom';
import {
  ACTIVITY_KIND_LABELS,
  DEAL_STAGES,
  DEAL_STAGE_LABELS,
  groupDealsByStage,
  isActivityOverdue,
} from './erp';
import { parseCrmDealForm } from './forening_crm_forms';
import { formatDecimalInput, isoDate, kroner, todayIso } from './format';
import { t } from './i18n';
import { canInCompany, loadSession, redirectToLogin } from './session';

export function mountCrmPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const board = el<HTMLDivElement>('#pipeline-board');
  const toggleClosedStages = el<HTMLInputElement>('#toggle-closed-stages');
  const toggleClosedLabel = el<HTMLSpanElement>('#toggle-closed-label');
  const toggleDealFormBtn = el<HTMLButtonElement>('#toggle-deal-form');
  const toggleContactFormBtn = el<HTMLButtonElement>('#toggle-contact-form');
  const toggleActivityFormBtn = el<HTMLButtonElement>('#toggle-activity-form');
  const dealForm = el<HTMLFormElement>('#deal-form');
  const dealStatus = el<HTMLParagraphElement>('#deal-status');
  const contactForm = el<HTMLFormElement>('#contact-form');
  const contactStatus = el<HTMLParagraphElement>('#contact-status');
  const contactsBody = el<HTMLTableSectionElement>('#contacts-body');
  const contactsEmpty = el<HTMLDivElement>('#contacts-empty');
  const filterContactParty = el<HTMLSelectElement>('#filter-contact-party');
  const contactSearch = el<HTMLInputElement>('#contact-search');
  const activityForm = el<HTMLFormElement>('#activity-form');
  const activityStatus = el<HTMLParagraphElement>('#activity-status');
  const activitiesBody = el<HTMLTableSectionElement>('#activities-body');
  const activitiesEmpty = el<HTMLParagraphElement>('#activities-empty');
  const filterUpcoming = el<HTMLInputElement>('#filter-upcoming');

  function setPanelOpen(
    formEl: HTMLFormElement,
    toggleBtn: HTMLButtonElement,
    closedLabel: string,
    open: boolean,
  ): void {
    show(formEl, open);
    toggleBtn.setAttribute('aria-expanded', String(open));
    toggleBtn.textContent = open ? 'Skjul skjema' : closedLabel;
    toggleBtn.classList.toggle('btn-primary', !open);
    toggleBtn.classList.toggle('btn-ghost', open);
    if (open) {
      formEl.querySelector<HTMLElement>('input:not([type="hidden"]), select, textarea')?.focus();
    }
  }

  let company: Company;
  let parties: Party[] = [];
  let quotes: QuoteResponse[] = [];
  let summary: PipelineSummary | null = null;
  let deals: CrmDeal[] = [];
  let contacts: PartyContact[] = [];
  let activities: CrmActivity[] = [];
  const refreshAllSeq = createRequestSequence();
  const activitiesSeq = createRequestSequence();

  function positiveIntId(raw: unknown): number | null {
    const text = String(raw ?? '').trim();
    if (text === '') return null;
    const num = Number(text);
    return Number.isInteger(num) && num > 0 ? num : null;
  }

  function mayWrite(): boolean {
    return canInCompany(company, 'ledger:write');
  }

  function fillSelect(
    select: HTMLSelectElement,
    items: Array<{ value: string; label: string }>,
    placeholder: string,
  ): void {
    const prev = select.value;
    select.replaceChildren();
    const empty = document.createElement('option');
    empty.value = '';
    empty.textContent = placeholder;
    select.append(empty);
    for (const item of items) {
      const opt = document.createElement('option');
      opt.value = item.value;
      opt.textContent = item.label;
      select.append(opt);
    }
    if (prev && Array.from(select.options).some((o) => o.value === prev)) {
      select.value = prev;
    }
  }

  function syncDropdowns(): void {
    const partyOpts = parties.map((p) => ({ value: String(p.id), label: p.name }));
    const contactOpts = contacts.map((c) => ({
      value: String(c.id),
      label: `${c.full_name} (${c.party_name})`,
    }));
    const quoteOpts = quotes.map((q) => ({
      value: String(q.id),
      label: `${q.quote_number} - ${q.buyer_name}`,
    }));
    const dealOpts = deals.map((d) => ({ value: String(d.id), label: d.title }));

    fillSelect(el<HTMLSelectElement>('#deal-party'), partyOpts, 'Ingen valgt');
    fillSelect(el<HTMLSelectElement>('#deal-contact'), contactOpts, 'Ingen valgt');
    fillSelect(el<HTMLSelectElement>('#deal-quote'), quoteOpts, 'Ingen valgt');
    fillSelect(el<HTMLSelectElement>('#contact-party'), partyOpts, 'Velg kunde / leverandør …');
    fillSelect(filterContactParty, partyOpts, 'Alle parter');
    fillSelect(el<HTMLSelectElement>('#act-party'), partyOpts, 'Ingen valgt');
    fillSelect(el<HTMLSelectElement>('#act-deal'), dealOpts, 'Ingen valgt');
  }

  function renderSummary(): void {
    if (summary === null) return;
    el('#kpi-open-value').textContent = kroner(summary.open_pipeline_value_nok);
    el('#kpi-open-count').textContent = `${summary.open_deal_count} åpne muligheter`;
    el('#kpi-weighted').textContent = kroner(summary.open_weighted_value_nok);
    el('#kpi-won').textContent = kroner(summary.won_value_nok);
    el('#kpi-winrate').textContent =
      summary.win_rate_percent !== null
        ? `Vinnrate: ${formatDecimalInput(summary.win_rate_percent)} % (${summary.won_deal_count} vunnet / ${summary.lost_deal_count} tapt)`
        : 'Vinnrate: -';
    el('#kpi-overdue').textContent = String(summary.overdue_activities_count);
    el('#kpi-upcoming').textContent = `${summary.upcoming_activities_count} kommende oppgaver`;
    el('#kpi-overdue-card').classList.toggle('is-danger', summary.overdue_activities_count > 0);
  }

  function renderBoard(): void {
    board.replaceChildren();
    const allColumns = groupDealsByStage(deals);
    const closedCount = deals.filter((d) => d.stage === 'vunnet' || d.stage === 'tapt').length;
    toggleClosedLabel.textContent =
      closedCount > 0 ? `Vis vunnet og tapt (${closedCount})` : 'Vis vunnet og tapt';

    const showClosed = toggleClosedStages.checked;
    board.dataset.showClosed = String(showClosed);
    const columns = showClosed
      ? allColumns
      : allColumns.filter((col) => col.stage !== 'vunnet' && col.stage !== 'tapt');
    const stageMap = new Map(summary?.stages.map((s) => [s.stage, s]) ?? []);

    for (const col of columns) {
      const colEl = document.createElement('div');
      colEl.className = 'stage-col';

      const stats = stageMap.get(col.stage);
      const head = document.createElement('div');
      head.className = 'stage-head';
      const titleRow = document.createElement('div');
      titleRow.className = 'stage-title';
      const nameSpan = document.createElement('span');
      nameSpan.textContent = col.label;
      const countSpan = document.createElement('span');
      countSpan.className = 'badge';
      countSpan.textContent = String(col.deals.length);
      titleRow.append(nameSpan, countSpan);

      const tot = document.createElement('span');
      tot.className = 'stage-total';
      tot.textContent = stats
        ? `Vektet: ${kroner(stats.weighted_value_nok)}`
        : 'Vektet: 0,00 kr';
      head.append(titleRow, tot);
      colEl.append(head);

      if (col.deals.length === 0) {
        const empty = document.createElement('p');
        empty.className = 'stage-empty';
        empty.textContent = 'Ingen i denne fasen';
        colEl.append(empty);
      }

      for (const deal of col.deals) {
        const card = document.createElement('article');
        card.className = 'deal-card';

        const title = document.createElement('div');
        title.className = 'deal-title';
        title.setAttribute('data-no-translate', '');
        title.textContent = deal.title;
        card.append(title);

        if (deal.party_name || deal.contact_name) {
          const partyLine = document.createElement('div');
          partyLine.className = 'deal-meta';
          partyLine.setAttribute('data-no-translate', '');
          partyLine.textContent = [deal.party_name, deal.contact_name].filter(Boolean).join(' · ');
          card.append(partyLine);
        }

        const amountLine = document.createElement('div');
        amountLine.className = 'deal-amount';
        amountLine.textContent = `${kroner(deal.value_nok)} (${deal.probability_percent} %)`;
        card.append(amountLine);

        const weightedLine = document.createElement('div');
        weightedLine.className = 'deal-meta';
        weightedLine.textContent = `Vektet: ${kroner(deal.weighted_value_nok)}`;
        card.append(weightedLine);

        if (deal.expected_close_date || deal.quote_number) {
          const extra = document.createElement('div');
          extra.className = 'deal-meta';
          extra.textContent = [
            deal.expected_close_date ? `Avklaring: ${isoDate(deal.expected_close_date)}` : null,
            deal.quote_number ? `Tilbud ${deal.quote_number}` : null,
          ]
            .filter(Boolean)
            .join(' · ');
          card.append(extra);
        }

        if (deal.notes) {
          const notesEl = document.createElement('p');
          notesEl.className = 'deal-notes';
          notesEl.setAttribute('data-no-translate', '');
          notesEl.textContent = deal.notes;
          card.append(notesEl);
        }

        if (mayWrite()) {
          const controls = document.createElement('div');
          controls.className = 'deal-controls';

          const stageSelect = document.createElement('select');
          stageSelect.className = 'deal-stage-select';
          stageSelect.setAttribute('aria-label', `Flytt fase for ${deal.title}`);
          for (const st of DEAL_STAGES) {
            const opt = document.createElement('option');
            opt.value = st;
            opt.textContent = DEAL_STAGE_LABELS[st];
            stageSelect.append(opt);
          }
          stageSelect.value = deal.stage;
          stageSelect.addEventListener('change', () => {
            if (!mayWrite()) return;
            const prevStage = deal.stage;
            const nextStage = stageSelect.value as DealStage;
            stageSelect.disabled = true;
            void updateCrmDeal(company.id, deal.id, { stage: nextStage })
              .then(() => {
                deal.stage = nextStage;
                return refreshSafely(refreshAll, () =>
                  setStatus(pageStatus, refreshFailedNotice(), 'ok'),
                );
              })
              .catch((err: unknown) => {
                stageSelect.value = prevStage;
                setStatus(
                  pageStatus,
                  err instanceof ApiError ? err.message : 'Kunne ikke oppdatere fase.',
                );
              })
              .finally(() => {
                stageSelect.disabled = false;
              });
          });

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn-link btn-link-danger';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            if (!mayWrite() || delBtn.disabled) return;
            if (
              !window.confirm(
                t(
                  `Slette salgsmuligheten «${deal.title}»?`,
                  `Delete sales opportunity "${deal.title}"?`,
                ),
              )
            )
              return;
            delBtn.disabled = true;
            void deleteCrmDeal(company.id, deal.id)
              .then(() =>
                refreshAfterWrite(
                  refreshAll,
                  pageStatus,
                  t('Salgsmuligheten er slettet.', 'Sales opportunity deleted.'),
                ),
              )
              .catch((err: unknown) => {
                delBtn.disabled = false;
                setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke slette.');
              });
          });

          controls.append(stageSelect, delBtn);
          card.append(controls);
        }
        colEl.append(card);
      }

      board.append(colEl);
    }
  }

  function renderContacts(): void {
    const term = contactSearch.value.trim().toLowerCase();
    const partyFilter = filterContactParty.value ? Number(filterContactParty.value) : null;
    const visible = contacts.filter((c) => {
      if (partyFilter !== null && c.party_id !== partyFilter) return false;
      if (!term) return true;
      return [c.full_name, c.party_name, c.role_title ?? '', c.email ?? '', c.phone ?? '']
        .join(' ')
        .toLowerCase()
        .includes(term);
    });

    contactsBody.replaceChildren();
    for (const contact of visible) {
      const tr = document.createElement('tr');

      const nameTd = document.createElement('td');
      const strong = document.createElement('strong');
      strong.setAttribute('data-no-translate', '');
      strong.textContent = contact.full_name;
      nameTd.append(strong);
      if (contact.is_primary) {
        const tag = document.createElement('span');
        tag.className = 'badge primary-tag';
        tag.textContent = 'Hovedkontakt';
        nameTd.append(tag);
      }

      const partyTd = document.createElement('td');
      partyTd.setAttribute('data-no-translate', '');
      partyTd.textContent = contact.party_name;
      const roleTd = document.createElement('td');
      if (contact.role_title) roleTd.setAttribute('data-no-translate', '');
      roleTd.textContent = contact.role_title ?? '-';
      const emailTd = document.createElement('td');
      if (contact.email) emailTd.setAttribute('data-no-translate', '');
      emailTd.textContent = contact.email ?? '-';
      const phoneTd = document.createElement('td');
      if (contact.phone) phoneTd.setAttribute('data-no-translate', '');
      phoneTd.textContent = contact.phone ?? '-';

      const actTd = document.createElement('td');
      if (mayWrite()) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn-link btn-link-danger';
        delBtn.textContent = 'Slett';
        delBtn.addEventListener('click', () => {
          if (!mayWrite() || delBtn.disabled) return;
          if (
            !window.confirm(
              t(
                `Slette kontaktpersonen «${contact.full_name}»?`,
                `Delete contact "${contact.full_name}"?`,
              ),
            )
          )
            return;
          delBtn.disabled = true;
          void deleteCrmContact(company.id, contact.id)
            .then(() =>
              refreshAfterWrite(
                refreshAll,
                pageStatus,
                t('Kontaktpersonen er slettet.', 'Contact deleted.'),
              ),
            )
            .catch((err: unknown) => {
              delBtn.disabled = false;
              setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke slette.');
            });
        });
        actTd.append(delBtn);
      }

      tr.append(nameTd, partyTd, roleTd, emailTd, phoneTd, actTd);
      contactsBody.append(tr);
    }
    show(contactsEmpty, visible.length === 0);
  }

  function renderActivities(): void {
    const today = todayIso();
    activitiesBody.replaceChildren();
    for (const act of activities) {
      const tr = document.createElement('tr');

      const doneTd = document.createElement('td');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = act.completed;
      box.disabled = !mayWrite();
      box.setAttribute('aria-label', `Marker «${act.subject}» som fullført`);
      box.addEventListener('change', () => {
        if (!mayWrite()) return;
        const nextChecked = box.checked;
        box.disabled = true;
        void updateCrmActivity(company.id, act.id, { completed: nextChecked })
          .then(() =>
            refreshSafely(refreshAll, () => setStatus(pageStatus, refreshFailedNotice(), 'ok')),
          )
          .catch((err: unknown) => {
            box.checked = !nextChecked;
            setStatus(
              pageStatus,
              err instanceof ApiError ? err.message : 'Kunne ikke oppdatere aktivitet.',
            );
          })
          .finally(() => {
            box.disabled = !mayWrite();
          });
      });
      doneTd.append(box);

      const kindTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = ACTIVITY_KIND_LABELS[act.activity_kind] ?? act.activity_kind;
      kindTd.append(badge);

      const subjTd = document.createElement('td');
      const subjTitle = document.createElement('div');
      subjTitle.className = act.completed ? 'act-subject act-done' : 'act-subject';
      subjTitle.setAttribute('data-no-translate', '');
      subjTitle.textContent = act.subject;
      subjTd.append(subjTitle);
      if (act.body) {
        const bodyEl = document.createElement('p');
        bodyEl.className = act.completed ? 'act-body act-done' : 'act-body';
        bodyEl.setAttribute('data-no-translate', '');
        bodyEl.textContent = act.body;
        subjTd.append(bodyEl);
      }

      const linkTd = document.createElement('td');
      const linkText = [act.party_name, act.deal_title].filter(Boolean).join(' · ');
      if (linkText) linkTd.setAttribute('data-no-translate', '');
      linkTd.textContent = linkText || '-';

      const dueTd = document.createElement('td');
      if (act.due_date) {
        dueTd.textContent = isoDate(act.due_date);
        if (isActivityOverdue(act, today)) dueTd.className = 'due-overdue';
      } else {
        dueTd.textContent = '-';
      }

      const actTd = document.createElement('td');
      if (mayWrite()) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn-link btn-link-danger';
        delBtn.textContent = 'Slett';
        delBtn.addEventListener('click', () => {
          if (!mayWrite() || delBtn.disabled) return;
          if (
            !window.confirm(
              t(
                `Slette aktiviteten «${act.subject}»?`,
                `Delete activity "${act.subject}"?`,
              ),
            )
          )
            return;
          delBtn.disabled = true;
          void deleteCrmActivity(company.id, act.id)
            .then(() =>
              refreshAfterWrite(
                refreshAll,
                pageStatus,
                t('Aktiviteten er slettet.', 'Activity deleted.'),
              ),
            )
            .catch((err: unknown) => {
              delBtn.disabled = false;
              setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke slette.');
            });
        });
        actTd.append(delBtn);
      }

      tr.append(doneTd, kindTd, subjTd, linkTd, dueTd, actTd);
      activitiesBody.append(tr);
    }
    show(activitiesEmpty, activities.length === 0);
  }

  async function refreshAll(): Promise<void> {
    const allTicket = refreshAllSeq.next();
    const actTicket = activitiesSeq.next();
    const [sumData, dealData, contactData, actData, partyData, quoteData] = await Promise.all([
      getCrmPipelineSummary(company.id),
      listCrmDeals(company.id),
      listCrmContacts(company.id),
      listCrmActivities(company.id, { upcoming_only: filterUpcoming.checked }),
      listParties(company.id),
      listQuotes(company.id),
    ]);
    if (!refreshAllSeq.isCurrent(allTicket)) return;
    summary = sumData;
    deals = dealData;
    contacts = contactData;
    parties = partyData;
    quotes = quoteData;

    syncDropdowns();
    renderSummary();
    renderBoard();
    renderContacts();
    if (activitiesSeq.isCurrent(actTicket)) {
      activities = actData;
      renderActivities();
    }
  }

  toggleClosedStages.addEventListener('change', renderBoard);
  toggleDealFormBtn.addEventListener('click', () => {
    const opening = dealForm.hidden;
    if (opening) setStatus(dealStatus, '');
    setPanelOpen(dealForm, toggleDealFormBtn, '+ Ny mulighet', opening);
  });
  el('#cancel-deal-form').addEventListener('click', () => {
    setPanelOpen(dealForm, toggleDealFormBtn, '+ Ny mulighet', false);
  });
  toggleContactFormBtn.addEventListener('click', () => {
    const opening = contactForm.hidden;
    if (opening) setStatus(contactStatus, '');
    setPanelOpen(contactForm, toggleContactFormBtn, '+ Ny kontakt', opening);
  });
  el('#cancel-contact-form').addEventListener('click', () => {
    setPanelOpen(contactForm, toggleContactFormBtn, '+ Ny kontakt', false);
  });
  toggleActivityFormBtn.addEventListener('click', () => {
    const opening = activityForm.hidden;
    if (opening) setStatus(activityStatus, '');
    setPanelOpen(activityForm, toggleActivityFormBtn, '+ Ny aktivitet', opening);
  });
  el('#cancel-activity-form').addEventListener('click', () => {
    setPanelOpen(activityForm, toggleActivityFormBtn, '+ Ny aktivitet', false);
  });

  filterContactParty.addEventListener('change', renderContacts);
  contactSearch.addEventListener('input', renderContacts);
  filterUpcoming.addEventListener('change', () => {
    void runLatest(
      activitiesSeq,
      () => listCrmActivities(company.id, { upcoming_only: filterUpcoming.checked }),
      (rows) => {
        activities = rows;
        renderActivities();
      },
      (err) => setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke hente CRM-data.'),
    );
  });

  dealForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = dealForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(dealStatus, '');
    const parsed = parseCrmDealForm(new FormData(dealForm));
    if (!parsed.ok) {
      setStatus(dealStatus, parsed.error);
      return;
    }
    if (submit) submit.disabled = true;
    void createCrmDeal(company.id, parsed.value)
      .then(async (saved) => {
        dealForm.reset();
        setPanelOpen(dealForm, toggleDealFormBtn, '+ Ny mulighet', false);
        if (saved.stage === 'vunnet' || saved.stage === 'tapt') toggleClosedStages.checked = true;
        await refreshAfterWrite(
          refreshAll,
          dealStatus,
          `Salgsmuligheten «${saved.title}» er opprettet.`,
        );
      })
      .catch((err: unknown) =>
        setStatus(
          dealStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke lagre salgsmulighet.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  contactForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = contactForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(contactStatus, '');
    const data = new FormData(contactForm);
    const partyId = Number(data.get('party_id'));
    const fullName = String(data.get('full_name') ?? '').trim();
    if (!Number.isInteger(partyId) || partyId <= 0) {
      setStatus(
        contactStatus,
        t('Velg kunde eller leverandør først.', 'Select a customer or supplier first.'),
      );
      return;
    }
    if (fullName === '') {
      setStatus(
        contactStatus,
        t('Skriv inn fullt navn på kontaktpersonen.', 'Enter the full name of the contact.'),
      );
      return;
    }
    if (submit) submit.disabled = true;
    void createCrmContact(company.id, {
      party_id: partyId,
      full_name: fullName,
      role_title: String(data.get('role_title') ?? '').trim() || null,
      email: String(data.get('email') ?? '').trim() || null,
      phone: String(data.get('phone') ?? '').trim() || null,
      is_primary: data.get('is_primary') === 'on',
    })
      .then(async (saved) => {
        contactForm.reset();
        setPanelOpen(contactForm, toggleContactFormBtn, '+ Ny kontakt', false);
        await refreshAfterWrite(
          refreshAll,
          contactStatus,
          `${saved.full_name} er lagt til som kontaktperson.`,
        );
      })
      .catch((err: unknown) =>
        setStatus(
          contactStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke lagre kontaktperson.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  activityForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = activityForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(activityStatus, '');
    const data = new FormData(activityForm);
    const subject = String(data.get('subject') ?? '').trim();
    if (subject === '') {
      setStatus(
        activityStatus,
        t('Skriv inn emne for aktiviteten.', 'Enter a subject for the activity.'),
      );
      return;
    }
    if (submit) submit.disabled = true;
    void createCrmActivity(company.id, {
      activity_kind: String(data.get('activity_kind') ?? 'oppgave') as ActivityKind,
      subject,
      body: String(data.get('body') ?? '').trim() || null,
      due_date: String(data.get('due_date') ?? '').trim() || null,
      party_id: positiveIntId(data.get('party_id')),
      deal_id: positiveIntId(data.get('deal_id')),
    })
      .then(async () => {
        activityForm.reset();
        setPanelOpen(activityForm, toggleActivityFormBtn, '+ Ny aktivitet', false);
        await refreshAfterWrite(refreshAll, activityStatus, 'Aktiviteten er lagret.');
      })
      .catch((err: unknown) =>
        setStatus(
          activityStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke lagre aktivitet.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const current = currentCompany(companies);
      if (current === undefined) return;
      company = current;

      const writable = mayWrite();
      show(el('#readonly'), !writable);
      show(toggleDealFormBtn, writable);
      show(toggleContactFormBtn, writable);
      show(toggleActivityFormBtn, writable);
      setPanelOpen(dealForm, toggleDealFormBtn, '+ Ny mulighet', false);
      setPanelOpen(contactForm, toggleContactFormBtn, '+ Ny kontakt', false);
      setPanelOpen(activityForm, toggleActivityFormBtn, '+ Ny aktivitet', false);

      await refreshAll();
      show(el('#loading'), false);
      show(el('#crm-content'), true);
    } catch (err: unknown) {
      show(el('#loading'), false);
      setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke hente CRM-data.');
    }
  });
}
