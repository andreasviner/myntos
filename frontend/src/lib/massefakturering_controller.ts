import {
  ApiError,
  getFakturaCatalogue,
  listFaktura,
  listParties,
  listQuotes,
  type Company,
  type Faktura,
  type FakturaCatalogue,
  type Party,
  type QuoteResponse,
} from './api';
import {
  addCustomerGroupMembers,
  createCustomerGroup,
  createMassInvoiceDrafts,
  deleteCustomerGroup,
  exportInkassoBundle,
  getAutoPurringPlan,
  listCustomerGroups,
  previewDueAutoPurring,
  removeCustomerGroupMember,
  runDueAutoPurring,
  updateAutoPurringPlan,
  type AutoPurringPreview,
  type CustomerGroup,
  type InkassoExportBundle,
  type ShareDocumentKind,
} from './api_portal';
import { refreshAfterWrite } from './async_guards';
import { currentCompany, loadCompanies } from './company';
import { clearStatus, el, setInputsDisabled, setStatus, show, triggerBlobDownload } from './dom';
import { t } from './i18n';
import {
  createMassLineRowElement,
  describeMassGroupBuyerStatus,
  formatMassInvoiceResultMessage,
  formatMemberClassificationSuffix,
  formatRunAutoPurringResult,
  parseMassBuyerTypeSelect,
  parseMassInvoiceLines,
  parsePaymentTermsDays,
  renderDuePreviewRows,
  renderInkassoBundleIntoDom,
  sanitizeDownloadFilename,
  tabFromMassefaktureringHash,
} from './massefakturering_page';
import { createPortalTabController } from './massefakturering_portal';
import { validateAutoPurringDays } from './portal';
import { canInCompany, loadSession, redirectToLogin } from './session';

export function mountMassefaktureringPage(): void {
  const loadingBox = el('#loading');
  const workspace = el('#utsendelse-workspace');
  const pageStatus = el('#page-status');
  const readonlyBanner = el('#readonly');

  let activeCompany: Company | null = null;
  let customers: Party[] = [];
  let groups: CustomerGroup[] = [];
  let catalogue: FakturaCatalogue | null = null;
  let issuedInvoices: Faktura[] = [];
  let quotes: QuoteResponse[] = [];
  let duePreview: AutoPurringPreview | null = null;
  let lastInkassoBundle: InkassoExportBundle | null = null;
  let groupsReloadSeq = 0;
  let duePreviewSeq = 0;
  let inkassoSeq = 0;

  function mayWrite(): boolean {
    return canInCompany(activeCompany, 'invoices:write');
  }

  function mayWriteForKind(kind: ShareDocumentKind): boolean {
    return kind === 'tilbud'
      ? canInCompany(activeCompany, 'quotes:write')
      : canInCompany(activeCompany, 'invoices:write');
  }

  function mayManagePurreplan(): boolean {
    return canInCompany(activeCompany, 'ledger:write');
  }

  function triggerDownload(blob: Blob, filename: string): void {
    triggerBlobDownload(blob, sanitizeDownloadFilename(filename, 'nedlasting'));
  }

  // --- Fanestyring ---
  const tabButtons = Array.from(document.querySelectorAll<HTMLButtonElement>('[data-portal-tab]'));
  const tabPanels: Record<string, HTMLElement> = {
    grupper: el('#panel-grupper'),
    purreplan: el('#panel-purreplan'),
    utsendelse: el('#panel-utsendelse'),
  };

  function selectTab(name: string, moveFocus = false): void {
    for (const btn of tabButtons) {
      const selected = btn.dataset.portalTab === name;
      btn.setAttribute('aria-selected', String(selected));
      btn.tabIndex = selected ? 0 : -1;
      if (selected && moveFocus) btn.focus();
    }
    for (const [key, panel] of Object.entries(tabPanels)) {
      show(panel, key === name);
    }
  }

  for (let i = 0; i < tabButtons.length; i += 1) {
    const btn = tabButtons[i];
    btn.addEventListener('click', () => {
      const target = btn.dataset.portalTab;
      if (target) selectTab(target);
    });
    btn.addEventListener('keydown', (event) => {
      let nextIdx: number | null = null;
      if (event.key === 'ArrowRight') nextIdx = (i + 1) % tabButtons.length;
      else if (event.key === 'ArrowLeft') nextIdx = (i - 1 + tabButtons.length) % tabButtons.length;
      else if (event.key === 'Home') nextIdx = 0;
      else if (event.key === 'End') nextIdx = tabButtons.length - 1;
      if (nextIdx === null) return;
      event.preventDefault();
      const target = tabButtons[nextIdx]?.dataset.portalTab;
      if (target) selectTab(target, true);
    });
  }

  const applyHashTab = (): void => {
    const hashed = tabFromMassefaktureringHash(window.location.hash);
    if (hashed !== null) selectTab(hashed);
  };
  applyHashTab();
  window.addEventListener('hashchange', applyHashTab);

  // --- Fane 1: Kundegrupper og massefakturering ---
  const groupsListEl = el('#groups-list');
  const groupsEmptyEl = el('#groups-empty');
  const groupsListStatus = el('#groups-list-status');
  const massGroupSelect = el<HTMLSelectElement>('#mass-group-select');
  const massBuyerTypeSelect = el<HTMLSelectElement>('#mass-buyer-is-business');
  const massGroupOrgnrNote = el<HTMLParagraphElement>('#mass-group-orgnr-note');
  const massLinesContainer = el('#mass-lines-container');

  function syncMassGroupBuyerNote(): void {
    const groupId = Number(massGroupSelect.value);
    const group = groups.find((g) => g.id === groupId);
    const note = describeMassGroupBuyerStatus(
      group,
      parseMassBuyerTypeSelect(massBuyerTypeSelect.value),
    );
    massGroupOrgnrNote.textContent = note;
    show(massGroupOrgnrNote, note !== '');
  }

  massGroupSelect.addEventListener('change', syncMassGroupBuyerNote);
  massBuyerTypeSelect.addEventListener('change', syncMassGroupBuyerNote);

  function addMassLineRow(): void {
    const rawOptions = catalogue?.tax_options ?? [
      { tax_code: '3', label: '25 % (alminnelig sats)' },
      { tax_code: '0', label: 'Ikke mva-registrert' },
    ];
    const row = createMassLineRowElement(
      rawOptions,
      activeCompany?.vat_registered ?? true,
      (targetRow) => {
        if (massLinesContainer.children.length > 1) targetRow.remove();
      },
    );
    massLinesContainer.append(row);
  }

  function renderGroups(): void {
    const writable = mayWrite();
    groupsListEl.replaceChildren();
    show(groupsEmptyEl, groups.length === 0);

    // Oppdater nedtrekksliste for massefakturering
    const prevSelected = massGroupSelect.value;
    massGroupSelect.replaceChildren();
    if (groups.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Ingen kundegrupper ennå';
      massGroupSelect.append(opt);
    } else {
      for (const group of groups) {
        const opt = document.createElement('option');
        opt.value = String(group.id);
        opt.textContent = `${group.name} (${group.member_count} kunder · ${group.default_payment_terms_days} dager)`;
        massGroupSelect.append(opt);
      }
      if (groups.some((g) => String(g.id) === prevSelected)) {
        massGroupSelect.value = prevSelected;
      }
    }

    for (const group of groups) {
      const card = document.createElement('article');
      card.className = 'group-card';

      const head = document.createElement('div');
      head.className = 'group-head';
      const headText = document.createElement('div');
      const h3 = document.createElement('h3');
      h3.className = 'group-title';
      h3.setAttribute('data-no-translate', '');
      h3.textContent = group.name;
      const meta = document.createElement('p');
      meta.className = 'group-meta';
      meta.textContent = `${group.member_count} kunder · Standard frist ${group.default_payment_terms_days} dager${group.description ? ` · ${group.description}` : ''}`;
      headText.append(h3, meta);
      head.append(headText);

      if (writable) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small';
        delBtn.textContent = 'Slett gruppe';
        delBtn.addEventListener('click', () => {
          if (!activeCompany || delBtn.disabled) return;
          if (
            !window.confirm(
              t(
                `Slette kundegruppen «${group.name}»? Kundene blir ikke slettet.`,
                `Delete customer group "${group.name}"? The customers will not be deleted.`,
              ),
            )
          ) {
            return;
          }
          delBtn.disabled = true;
          clearStatus(groupsListStatus);
          void deleteCustomerGroup(activeCompany.id, group.id)
            .then(() =>
              refreshAfterWrite(
                reloadGroups,
                groupsListStatus,
                t(
                  `Kundegruppen «${group.name}» er slettet.`,
                  `Customer group "${group.name}" deleted.`,
                ),
              ),
            )
            .catch((error: unknown) => {
              setStatus(
                groupsListStatus,
                error instanceof ApiError ? error.message : 'Kunne ikke slette kundegruppen.',
              );
              delBtn.disabled = false;
            });
        });
        head.append(delBtn);
      }
      card.append(head);

      const chips = document.createElement('div');
      chips.className = 'member-chips';
      if (group.members.length === 0) {
        const empty = document.createElement('span');
        empty.className = 'group-meta';
        empty.textContent = 'Ingen kunder i gruppen ennå.';
        chips.append(empty);
      } else {
        for (const member of group.members) {
          const chip = document.createElement('span');
          chip.className = 'member-chip';
          const nameSpan = document.createElement('span');
          nameSpan.setAttribute('data-no-translate', '');
          nameSpan.textContent = member.name;
          chip.append(nameSpan);
          const suffix = formatMemberClassificationSuffix(member);
          if (suffix !== '') {
            const suffixSpan = document.createElement('span');
            suffixSpan.textContent = suffix;
            chip.append(suffixSpan);
          }
          if (writable) {
            const rm = document.createElement('button');
            rm.type = 'button';
            rm.className = 'chip-remove';
            rm.title = `Fjern ${member.name}`;
            rm.setAttribute('aria-label', `Fjern ${member.name} fra ${group.name}`);
            rm.textContent = '×';
            rm.addEventListener('click', () => {
              if (!activeCompany || rm.disabled) return;
              rm.disabled = true;
              clearStatus(groupsListStatus);
              void removeCustomerGroupMember(activeCompany.id, group.id, member.party_id)
                .then(() =>
                  refreshAfterWrite(
                    reloadGroups,
                    groupsListStatus,
                    t(
                      `Fjernet ${member.name} fra «${group.name}».`,
                      `Removed ${member.name} from "${group.name}".`,
                    ),
                  ),
                )
                .catch((error: unknown) => {
                  setStatus(
                    groupsListStatus,
                    error instanceof ApiError ? error.message : 'Kunne ikke fjerne kunden.',
                  );
                  rm.disabled = false;
                });
            });
            chip.append(rm);
          }
          chips.append(chip);
        }
      }
      card.append(chips);

      if (writable) {
        const existingIds = new Set(group.members.map((m) => m.party_id));
        const available = customers.filter((c) => !existingIds.has(c.id));
        if (available.length > 0) {
          const addRow = document.createElement('div');
          addRow.className = 'member-add-row';
          const select = document.createElement('select');
          select.setAttribute('aria-label', t('Velg kunde å legge til', 'Choose customer to add'));
          for (const cust of available) {
            const opt = document.createElement('option');
            opt.value = String(cust.id);
            opt.setAttribute('data-no-translate', '');
            opt.textContent = cust.orgnr ? `${cust.name} (${cust.orgnr})` : cust.name;
            select.append(opt);
          }
          const addBtn = document.createElement('button');
          addBtn.type = 'button';
          addBtn.className = 'btn btn-ghost btn-small';
          addBtn.textContent = 'Legg til';
          addBtn.addEventListener('click', () => {
            if (!activeCompany || !select.value || addBtn.disabled) return;
            addBtn.disabled = true;
            clearStatus(groupsListStatus);
            void addCustomerGroupMembers(activeCompany.id, group.id, [Number(select.value)])
              .then(() =>
                refreshAfterWrite(
                  reloadGroups,
                  groupsListStatus,
                  t('Kunden er lagt til i gruppen.', 'Customer added to the group.'),
                ),
              )
              .catch((error: unknown) => {
                setStatus(
                  groupsListStatus,
                  error instanceof ApiError ? error.message : 'Kunne ikke legge til kunden.',
                );
              })
              .finally(() => {
                addBtn.disabled = false;
              });
          });
          addRow.append(select, addBtn);
          card.append(addRow);
        }
      }

      groupsListEl.append(card);
    }
    syncMassGroupBuyerNote();
  }

  async function reloadGroups(): Promise<void> {
    if (!activeCompany) return;
    const seq = ++groupsReloadSeq;
    const companyId = activeCompany.id;
    const fetched = await listCustomerGroups(companyId);
    if (seq !== groupsReloadSeq || activeCompany?.id !== companyId) return;
    groups = fetched;
    renderGroups();
  }

  el('#add-mass-line-btn').addEventListener('click', addMassLineRow);

  const createGroupForm = el<HTMLFormElement>('#create-group-form');
  createGroupForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const submitBtn = el<HTMLButtonElement>('#create-group-btn');
    if (!activeCompany || !mayWrite() || submitBtn.disabled) return;
    const statusNode = el('#group-form-status');
    clearStatus(statusNode);

    const fd = new FormData(createGroupForm);
    const name = String(fd.get('name') ?? '').trim();
    const description = String(fd.get('description') ?? '').trim() || null;
    if (!name) {
      setStatus(statusNode, 'Skriv inn et gruppenavn.');
      return;
    }
    const parsedTerms = parsePaymentTermsDays(
      String(fd.get('default_payment_terms_days') ?? ''),
      14,
    );
    if (!parsedTerms.ok) {
      setStatus(statusNode, parsedTerms.error);
      return;
    }

    submitBtn.disabled = true;
    void createCustomerGroup(activeCompany.id, {
      name,
      description,
      default_payment_terms_days: parsedTerms.value,
    })
      .then(() => {
        createGroupForm.reset();
        return refreshAfterWrite(reloadGroups, statusNode, `Kundegruppen «${name}» er opprettet.`);
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke opprette kundegruppen.',
        );
      })
      .finally(() => {
        submitBtn.disabled = false;
      });
  });

  const massForm = el<HTMLFormElement>('#mass-invoice-form');
  massForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const submitBtn = el<HTMLButtonElement>('#mass-submit-btn');
    if (!activeCompany || !mayWrite() || submitBtn.disabled) return;
    const statusNode = el('#mass-status');
    clearStatus(statusNode);
    show(el('#mass-result-banner'), false);

    const groupId = Number(massGroupSelect.value);
    if (!groupId) {
      setStatus(statusNode, 'Velg en kundegruppe først.');
      return;
    }

    const defaultTaxCode = activeCompany.vat_registered ? '3' : '0';
    const parsed = parseMassInvoiceLines(
      Array.from(massLinesContainer.querySelectorAll<HTMLElement>('.mass-line-row')).map((row) => ({
        description: row.querySelector<HTMLInputElement>('[data-field="description"]')?.value ?? '',
        quantity: row.querySelector<HTMLInputElement>('[data-field="quantity"]')?.value ?? '',
        unit_price: row.querySelector<HTMLInputElement>('[data-field="unit_price"]')?.value ?? '',
        tax_code:
          row.querySelector<HTMLSelectElement>('[data-field="tax_code"]')?.value ?? defaultTaxCode,
      })),
      defaultTaxCode,
    );
    if (!parsed.ok) {
      setStatus(statusNode, parsed.error);
      return;
    }
    const { lines } = parsed;

    const fd = new FormData(massForm);
    const parsedDue = parsePaymentTermsDays(String(fd.get('due_days') ?? ''), null);
    if (!parsedDue.ok) {
      setStatus(statusNode, parsedDue.error);
      return;
    }
    const dueDaysParsed = parsedDue.value;
    const deliveryDate = String(fd.get('delivery_date') ?? '').trim() || null;
    const orderRef = String(fd.get('order_reference') ?? '').trim() || null;
    const note = String(fd.get('note') ?? '').trim() || null;
    const buyerIsBusiness = parseMassBuyerTypeSelect(massBuyerTypeSelect.value);

    submitBtn.disabled = true;
    void createMassInvoiceDrafts(activeCompany.id, groupId, {
      due_days: dueDaysParsed,
      delivery_date: deliveryDate,
      order_reference: orderRef,
      note,
      ...(buyerIsBusiness !== null ? { buyer_is_business: buyerIsBusiness } : {}),
      lines,
    })
      .then((res) => {
        el('#mass-result-text').textContent = formatMassInvoiceResultMessage(res);
        show(el('#mass-result-banner'), true);
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke opprette fakturautkast.',
        );
      })
      .finally(() => {
        submitBtn.disabled = false;
      });
  });

  // --- Fane 2: Automatisk purreplan og inkasso ---
  function renderDuePreview(preview: AutoPurringPreview): void {
    duePreview = preview;
    const badge = el('#due-purring-badge');
    badge.textContent = String(preview.due_count);
    show(badge, preview.due_count > 0);

    const tbody = el('#due-table-body');
    tbody.replaceChildren();
    show(el('#due-empty'), preview.items.length === 0);
    show(el('#due-table-wrap'), preview.items.length > 0);

    const runBtn = el<HTMLButtonElement>('#run-due-btn');
    const hasRunnable = preview.items.some((item) => item.allowed);
    runBtn.disabled = !mayWrite() || !hasRunnable;
    renderDuePreviewRows(preview.items, tbody);
  }

  async function reloadPurreplan(): Promise<void> {
    if (!activeCompany) return;
    const seq = ++duePreviewSeq;
    const companyId = activeCompany.id;
    const [plan, preview] = await Promise.all([
      getAutoPurringPlan(companyId),
      previewDueAutoPurring(companyId),
    ]);
    if (seq !== duePreviewSeq || activeCompany?.id !== companyId) return;
    el<HTMLInputElement>('#plan-enabled').checked = plan.enabled;
    el<HTMLInputElement>('#plan-reminder-days').value = String(plan.reminder_days_after_due);
    el<HTMLInputElement>('#plan-purring-days').value = String(plan.purring_days_after_due);
    el<HTMLInputElement>('#plan-inkasso-days').value = String(plan.inkassovarsel_days_after_due);
    el<HTMLInputElement>('#plan-interest').checked = plan.include_default_interest;
    el<HTMLInputElement>('#plan-auto-email').checked = plan.auto_email_via_eea;
    renderDuePreview(preview);
  }

  el<HTMLFormElement>('#purreplan-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const saveBtn = el<HTMLButtonElement>('#save-purreplan-btn');
    if (!activeCompany || !mayManagePurreplan() || saveBtn.disabled) return;
    const statusNode = el('#purreplan-status');
    clearStatus(statusNode);

    const reminderDays = Number(el<HTMLInputElement>('#plan-reminder-days').value);
    const purringDays = Number(el<HTMLInputElement>('#plan-purring-days').value);
    const inkassovarselDays = Number(el<HTMLInputElement>('#plan-inkasso-days').value);
    const err = validateAutoPurringDays({ reminderDays, purringDays, inkassovarselDays });
    if (err) {
      setStatus(statusNode, err);
      return;
    }

    saveBtn.disabled = true;
    void updateAutoPurringPlan(activeCompany.id, {
      enabled: el<HTMLInputElement>('#plan-enabled').checked,
      reminder_days_after_due: reminderDays,
      purring_days_after_due: purringDays,
      inkassovarsel_days_after_due: inkassovarselDays,
      include_default_interest: el<HTMLInputElement>('#plan-interest').checked,
      auto_email_via_eea: el<HTMLInputElement>('#plan-auto-email').checked,
    })
      .then(() => refreshAfterWrite(reloadPurreplan, statusNode, 'Purreplanen er lagret.'))
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke lagre purreplanen.',
        );
      })
      .finally(() => {
        saveBtn.disabled = !mayManagePurreplan();
      });
  });

  el('#refresh-due-btn').addEventListener('click', () => {
    if (!activeCompany) return;
    const btn = el<HTMLButtonElement>('#refresh-due-btn');
    if (btn.disabled) return;
    const statusNode = el('#due-status');
    clearStatus(statusNode);
    const seq = ++duePreviewSeq;
    const companyId = activeCompany.id;
    btn.disabled = true;
    void previewDueAutoPurring(companyId)
      .then((preview) => {
        if (seq !== duePreviewSeq || activeCompany?.id !== companyId) return;
        renderDuePreview(preview);
      })
      .catch((error: unknown) => {
        if (seq !== duePreviewSeq || activeCompany?.id !== companyId) return;
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke hente forfalte fakturaer.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  el('#run-due-btn').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#run-due-btn');
    const hasRunnable = duePreview?.items.some((item) => item.allowed) ?? false;
    if (!activeCompany || !mayWrite() || !hasRunnable || btn.disabled) return;
    const statusNode = el('#due-status');
    clearStatus(statusNode);
    btn.disabled = true;
    void runDueAutoPurring(activeCompany.id, {})
      .then((res) => {
        const outcome = formatRunAutoPurringResult(res);
        return refreshAfterWrite(reloadPurreplan, statusNode, outcome.message).then(() => {
          if (outcome.tone === 'error') statusNode.dataset.tone = 'error';
        });
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke kjøre forfalte purringer.',
        );
      })
      .finally(() => {
        const stillRunnable = duePreview?.items.some((item) => item.allowed) ?? false;
        btn.disabled = !mayWrite() || !stillRunnable;
      });
  });

  function renderInkassoBundle(bundle: InkassoExportBundle): void {
    lastInkassoBundle = bundle;
    const summaryEl = el('#inkasso-summary');
    renderInkassoBundleIntoDom(bundle, summaryEl, el('#inkasso-table-body'));
    show(summaryEl, true);
    show(el('#download-inkasso-csv-btn'), bundle.cases.length > 0);
    show(el('#inkasso-table-wrap'), bundle.cases.length > 0);
  }

  el('#build-inkasso-btn').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#build-inkasso-btn');
    if (!activeCompany || btn.disabled) return;
    const statusNode = el('#inkasso-status');
    clearStatus(statusNode);
    const seq = ++inkassoSeq;
    const companyId = activeCompany.id;
    btn.disabled = true;
    void exportInkassoBundle(companyId)
      .then((bundle) => {
        if (seq !== inkassoSeq || activeCompany?.id !== companyId) return;
        renderInkassoBundle(bundle);
        if (bundle.case_count === 0) {
          setStatus(statusNode, 'Ingen forfalte ubetalte fakturaer å eksportere.', 'ok');
        } else {
          setStatus(
            statusNode,
            `Bygget inkassopakke med ${bundle.case_count} saker. Klar for CSV-nedlasting.`,
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (seq !== inkassoSeq || activeCompany?.id !== companyId) return;
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke lage inkassopakke.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  el('#download-inkasso-csv-btn').addEventListener('click', () => {
    if (!lastInkassoBundle) return;
    const blob = new Blob([lastInkassoBundle.csv_content], { type: 'text/csv;charset=utf-8' });
    triggerDownload(
      blob,
      sanitizeDownloadFilename(lastInkassoBundle.csv_filename, 'inkasso.csv'),
    );
  });

  // --- Fane 3: Kundelenker, pakkseddel og EØS-dokument-e-post ---
  const portalTab = createPortalTabController({
    getCompany: () => activeCompany,
    mayWriteForKind,
    getIssuedInvoices: () => issuedInvoices,
    getQuotes: () => quotes,
    getCustomers: () => customers,
    triggerDownload,
  });

  // --- Oppstart ---
  async function init(): Promise<void> {
    const session = await loadSession();
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      const company = currentCompany(companies);
      if (company === undefined) {
        window.location.href = '/nytt-selskap/';
        return;
      }
      activeCompany = company;
      if (!canInCompany(company, 'invoices:read')) {
        show(loadingBox, false);
        setStatus(
          pageStatus,
          t(
            'Rollen din har ikke tilgang til utsendelse, kundegrupper og purreplan.',
            'Your role does not have access to dispatch, customer groups, and reminder schedules.',
          ),
        );
        return;
      }

      const writable = mayWrite();
      const canManagePlan = mayManagePurreplan();
      show(readonlyBanner, !writable);
      show(el('#new-group-card'), writable);
      show(el('#mass-invoice-card'), writable);
      setInputsDisabled(
        [
          el<HTMLInputElement>('#plan-enabled'),
          el<HTMLInputElement>('#plan-reminder-days'),
          el<HTMLInputElement>('#plan-purring-days'),
          el<HTMLInputElement>('#plan-inkasso-days'),
          el<HTMLInputElement>('#plan-interest'),
          el<HTMLInputElement>('#plan-auto-email'),
        ],
        !canManagePlan,
      );
      el<HTMLButtonElement>('#save-purreplan-btn').disabled = !canManagePlan;
      el<HTMLButtonElement>('#create-share-link-btn').disabled = !writable;
      el<HTMLButtonElement>('#send-email-btn').disabled = !writable;

      const [partyList, cat, invoices, quoteList] = await Promise.all([
        listParties(company.id),
        getFakturaCatalogue(),
        listFaktura(company.id, 200),
        listQuotes(company.id),
      ]);
      customers = partyList.filter((p) => p.party_type === 'kunde');
      catalogue = cat;
      issuedInvoices = invoices.filter((inv) => inv.status === 'utstedt');
      quotes = quoteList;

      addMassLineRow();
      portalTab.populateShareDocumentPicker();
      await Promise.all([reloadGroups(), reloadPurreplan(), portalTab.reloadShareLinksAndLogs()]);

      show(loadingBox, false);
      show(workspace, true);
    } catch (error: unknown) {
      show(loadingBox, false);
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : 'Vi fikk ikke lastet utsendelse og purreplan.',
      );
    }
  }

  void init();
}
