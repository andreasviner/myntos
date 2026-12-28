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
  type MassInvoiceLineInput,
} from './api_portal';
import { normaliseAmount } from './amount';
import { currentCompany, loadCompanies } from './company';
import { clearStatus, el, setStatus, show } from './dom';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import {
  describeMassGroupBuyerStatus,
  formatMassInvoiceResultMessage,
  formatMemberClassificationSuffix,
  parseMassBuyerTypeSelect,
  renderInkassoBundleIntoDom,
} from './massefakturering_page';
import { createPortalTabController } from './massefakturering_portal';
import { reminderKindLabel, validateAutoPurringDays } from './portal';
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

  function mayWrite(): boolean {
    return canInCompany(activeCompany, 'invoices:write');
  }

  function mayManagePurreplan(): boolean {
    return canInCompany(activeCompany, 'ledger:write');
  }

  function triggerDownload(blob: Blob, filename: string): void {
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // --- Fanestyring ---
  const tabButtons = Array.from(document.querySelectorAll<HTMLButtonElement>('[data-portal-tab]'));
  const tabPanels: Record<string, HTMLElement> = {
    grupper: el('#panel-grupper'),
    purreplan: el('#panel-purreplan'),
    utsendelse: el('#panel-utsendelse'),
  };

  function selectTab(name: string): void {
    for (const btn of tabButtons) {
      btn.setAttribute('aria-selected', String(btn.dataset.portalTab === name));
    }
    for (const [key, panel] of Object.entries(tabPanels)) {
      show(panel, key === name);
    }
  }

  for (const btn of tabButtons) {
    btn.addEventListener('click', () => {
      const target = btn.dataset.portalTab;
      if (target) selectTab(target);
    });
  }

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
    const row = document.createElement('div');
    row.className = 'mass-line-row';

    const desc = document.createElement('input');
    desc.type = 'text';
    desc.placeholder = 'Beskrivelse, f.eks. Årskontingent 2026';
    desc.dataset.field = 'description';
    desc.maxLength = 500;

    const qty = document.createElement('input');
    qty.type = 'text';
    qty.value = '1';
    qty.placeholder = 'Antall';
    qty.dataset.field = 'quantity';

    const price = document.createElement('input');
    price.type = 'text';
    price.placeholder = 'Pris eks. mva';
    price.dataset.field = 'unit_price';

    const taxSelect = document.createElement('select');
    taxSelect.dataset.field = 'tax_code';
    const rawOptions = catalogue?.tax_options ?? [
      {
        tax_code: '3',
        label: '25 % (alminnelig sats)',
        income_account: '3000',
        note: '',
        rate_percent: '25',
      },
      {
        tax_code: '0',
        label: 'Ikke mva-registrert',
        income_account: '3100',
        note: '',
        rate_percent: '0',
      },
    ];
    const options =
      activeCompany && !activeCompany.vat_registered
        ? rawOptions.filter((opt) => opt.tax_code === '0')
        : rawOptions;
    for (const opt of options) {
      const optionEl = document.createElement('option');
      optionEl.value = opt.tax_code;
      optionEl.textContent = `${opt.tax_code}: ${opt.label}`;
      if (activeCompany && !activeCompany.vat_registered && opt.tax_code === '0') {
        optionEl.selected = true;
      }
      taxSelect.append(optionEl);
    }

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Fjern';
    removeBtn.addEventListener('click', () => {
      if (massLinesContainer.children.length > 1) row.remove();
    });

    row.append(desc, qty, price, taxSelect, removeBtn);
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
          if (!activeCompany) return;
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
            .then(() => reloadGroups())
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
          nameSpan.textContent = `${member.name}${formatMemberClassificationSuffix(member)}`;
          chip.append(nameSpan);
          if (writable) {
            const rm = document.createElement('button');
            rm.type = 'button';
            rm.className = 'chip-remove';
            rm.title = `Fjern ${member.name}`;
            rm.setAttribute('aria-label', `Fjern ${member.name} fra ${group.name}`);
            rm.textContent = '×';
            rm.addEventListener('click', () => {
              if (!activeCompany) return;
              rm.disabled = true;
              clearStatus(groupsListStatus);
              void removeCustomerGroupMember(activeCompany.id, group.id, member.party_id)
                .then(() => reloadGroups())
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
          for (const cust of available) {
            const opt = document.createElement('option');
            opt.value = String(cust.id);
            opt.textContent = cust.orgnr ? `${cust.name} (${cust.orgnr})` : cust.name;
            select.append(opt);
          }
          const addBtn = document.createElement('button');
          addBtn.type = 'button';
          addBtn.className = 'btn btn-ghost btn-small';
          addBtn.textContent = 'Legg til';
          addBtn.addEventListener('click', () => {
            if (!activeCompany || !select.value) return;
            addBtn.disabled = true;
            clearStatus(groupsListStatus);
            void addCustomerGroupMembers(activeCompany.id, group.id, [Number(select.value)])
              .then(() => reloadGroups())
              .catch((error: unknown) => {
                setStatus(
                  groupsListStatus,
                  error instanceof ApiError ? error.message : 'Kunne ikke legge til kunden.',
                );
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
    groups = await listCustomerGroups(activeCompany.id);
    renderGroups();
  }

  el('#add-mass-line-btn').addEventListener('click', addMassLineRow);

  const createGroupForm = el<HTMLFormElement>('#create-group-form');
  createGroupForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!activeCompany || !mayWrite()) return;
    const statusNode = el('#group-form-status');
    const submitBtn = el<HTMLButtonElement>('#create-group-btn');
    clearStatus(statusNode);

    const fd = new FormData(createGroupForm);
    const name = String(fd.get('name') ?? '').trim();
    const description = String(fd.get('description') ?? '').trim() || null;
    const terms = Number(fd.get('default_payment_terms_days') ?? 14);
    if (!name) {
      setStatus(statusNode, 'Skriv inn et gruppenavn.');
      return;
    }

    submitBtn.disabled = true;
    void createCustomerGroup(activeCompany.id, {
      name,
      description,
      default_payment_terms_days: Number.isFinite(terms) ? terms : 14,
    })
      .then(async () => {
        createGroupForm.reset();
        setStatus(statusNode, `Kundegruppen «${name}» er opprettet.`, 'ok');
        await reloadGroups();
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
    if (!activeCompany || !mayWrite()) return;
    const statusNode = el('#mass-status');
    const submitBtn = el<HTMLButtonElement>('#mass-submit-btn');
    clearStatus(statusNode);
    show(el('#mass-result-banner'), false);

    const groupId = Number(massGroupSelect.value);
    if (!groupId) {
      setStatus(statusNode, 'Velg en kundegruppe først.');
      return;
    }

    const lines: MassInvoiceLineInput[] = [];
    for (const row of Array.from(massLinesContainer.querySelectorAll<HTMLElement>('.mass-line-row'))) {
      const desc =
        row.querySelector<HTMLInputElement>('[data-field="description"]')?.value.trim() ?? '';
      const qtyRaw = row.querySelector<HTMLInputElement>('[data-field="quantity"]')?.value ?? '';
      const priceRaw =
        row.querySelector<HTMLInputElement>('[data-field="unit_price"]')?.value ?? '';
      const taxCode =
        row.querySelector<HTMLSelectElement>('[data-field="tax_code"]')?.value ?? '3';
      if (!desc) continue;
      const qty = normaliseAmount(qtyRaw);
      const price = normaliseAmount(priceRaw);
      if (qty === null || price === null) {
        setStatus(statusNode, 'Kontroller antall og pris på fakturalinjene.');
        return;
      }
      lines.push({
        description: desc,
        quantity: qty,
        unit_price: price,
        tax_code: taxCode,
      });
    }
    if (lines.length === 0) {
      setStatus(statusNode, 'Legg inn minst en fakturalinje med beskrivelse og pris.');
      return;
    }

    const fd = new FormData(massForm);
    const dueDaysRaw = String(fd.get('due_days') ?? '').trim();
    const deliveryDate = String(fd.get('delivery_date') ?? '').trim() || null;
    const orderRef = String(fd.get('order_reference') ?? '').trim() || null;
    const note = String(fd.get('note') ?? '').trim() || null;
    const buyerIsBusiness = parseMassBuyerTypeSelect(massBuyerTypeSelect.value);

    submitBtn.disabled = true;
    void createMassInvoiceDrafts(activeCompany.id, groupId, {
      due_days: dueDaysRaw ? Number(dueDaysRaw) : null,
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
    runBtn.disabled = !mayWrite() || preview.items.length === 0;

    for (const item of preview.items) {
      const tr = document.createElement('tr');
      const tdNo = document.createElement('td');
      tdNo.textContent = item.document_number;
      const tdBuyer = document.createElement('td');
      tdBuyer.textContent = item.buyer_name;
      const tdDue = document.createElement('td');
      tdDue.textContent = isoDate(item.due_date);
      const tdDays = document.createElement('td');
      tdDays.className = 'num';
      tdDays.textContent = String(item.days_overdue);
      const tdKind = document.createElement('td');
      tdKind.textContent = reminderKindLabel(item.recommended_kind);
      const tdFee = document.createElement('td');
      tdFee.className = 'num';
      tdFee.textContent = kroner(item.fee_amount);
      const tdInt = document.createElement('td');
      tdInt.className = 'num';
      tdInt.textContent = kroner(item.interest_amount);
      const tdTot = document.createElement('td');
      tdTot.className = 'num';
      tdTot.textContent = kroner(item.total_amount);
      tr.append(tdNo, tdBuyer, tdDue, tdDays, tdKind, tdFee, tdInt, tdTot);
      tbody.append(tr);
    }
  }

  async function reloadPurreplan(): Promise<void> {
    if (!activeCompany) return;
    const [plan, preview] = await Promise.all([
      getAutoPurringPlan(activeCompany.id),
      previewDueAutoPurring(activeCompany.id),
    ]);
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
    if (!activeCompany || !mayManagePurreplan()) return;
    const statusNode = el('#purreplan-status');
    const saveBtn = el<HTMLButtonElement>('#save-purreplan-btn');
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
      .then(async () => {
        setStatus(statusNode, 'Purreplanen er lagret.', 'ok');
        await reloadPurreplan();
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke lagre purreplanen.',
        );
      })
      .finally(() => {
        saveBtn.disabled = false;
      });
  });

  el('#refresh-due-btn').addEventListener('click', () => {
    if (!activeCompany) return;
    const statusNode = el('#due-status');
    clearStatus(statusNode);
    void previewDueAutoPurring(activeCompany.id)
      .then(renderDuePreview)
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke hente forfalte fakturaer.',
        );
      });
  });

  el('#run-due-btn').addEventListener('click', () => {
    if (!activeCompany || !mayWrite() || !duePreview || duePreview.items.length === 0) return;
    const statusNode = el('#due-status');
    const btn = el<HTMLButtonElement>('#run-due-btn');
    clearStatus(statusNode);
    btn.disabled = true;
    void runDueAutoPurring(activeCompany.id, {})
      .then(async (res) => {
        setStatus(
          statusNode,
          `Opprettet ${res.created_count} varsler med arkivert PDF.`,
          'ok',
        );
        await reloadPurreplan();
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError ? error.message : 'Kunne ikke kjøre forfalte purringer.',
        );
      })
      .finally(() => {
        btn.disabled = !mayWrite() || (duePreview?.items.length ?? 0) === 0;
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
    if (!activeCompany) return;
    const statusNode = el('#inkasso-status');
    const btn = el<HTMLButtonElement>('#build-inkasso-btn');
    clearStatus(statusNode);
    btn.disabled = true;
    void exportInkassoBundle(activeCompany.id)
      .then((bundle) => {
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
    triggerDownload(blob, lastInkassoBundle.csv_filename);
  });

  // --- Fane 3: Kundelenker, pakkseddel og EØS-dokument-e-post ---
  const portalTab = createPortalTabController({
    getCompany: () => activeCompany,
    mayWrite,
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

      const writable = mayWrite();
      show(readonlyBanner, !writable);
      show(el('#new-group-card'), writable);
      show(el('#mass-invoice-card'), writable);
      el<HTMLButtonElement>('#save-purreplan-btn').disabled = !mayManagePurreplan();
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
