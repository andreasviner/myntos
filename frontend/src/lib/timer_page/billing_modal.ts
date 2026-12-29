/**
 * Controller for the project billing preview `<dialog>` on `/timer/` (issue #54).
 *
 * Fetches fresh unbilled billable time entries and unbilled rebill outlays on open,
 * lets the user filter entries by period quick-picks or custom dates, toggle individual
 * entries and outlays independently, inspect live exact NOK preview totals, and submit
 * explicit `entry_ids` + `expense_ids` to `billTimeProject`.
 */

import {
  ApiError,
  billTimeProject,
  listRebillExpenses,
  listTimeEntries,
  type InvoiceProjectResult,
  type RebillExpense,
  type TimeEntry,
  type TimeInvoiceGroupBy,
} from '../api';
import type { ExtendedTimeProject } from '../api_timelister';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { createLoaderElement } from '../mascot';
import { durationSecondsFromEntry, formatDuration, formatEntryDuration } from '../timer';
import {
  computeBillingPeriodRange,
  computeBillingPreview,
  detectActivePreset,
  partitionEntriesByRange,
  type BillingDateRange,
  type BillingPeriodPreset,
} from '../timer_billing';
import { PROJECT_BILLING_CURRENCIES } from './profitability';

export interface BillingModalController {
  open: (
    project: ExtendedTimeProject,
    initialOptions: { groupBy: TimeInvoiceGroupBy; currencyCode: string },
  ) => void;
  rerenderLanguage: () => void;
}

export interface BillingModalOptions {
  getCompanyId: () => number;
  canWrite?: () => boolean;
  onBilled: (result: InvoiceProjectResult) => Promise<void>;
}

/** Wire up `#billing-dialog` rendered by `TimerBillingDialog.astro`. */
export function createBillingModalController(
  options: BillingModalOptions,
): BillingModalController {
  const dialog = el<HTMLDialogElement>('#billing-dialog');
  const form = el<HTMLFormElement>('#billing-form');
  const subtitle = el<HTMLParagraphElement>('#billing-dialog-subtitle');
  const statusEl = el<HTMLParagraphElement>('#billing-status');
  const loadingBox = el<HTMLDivElement>('#billing-loading');
  const bodyEl = el<HTMLDivElement>('#billing-body');
  const closeXBtn = el<HTMLButtonElement>('#billing-close-x');
  const cancelBtn = el<HTMLButtonElement>('#billing-cancel');
  const submitBtn = el<HTMLButtonElement>('#billing-submit');

  const periodControls = el<HTMLDivElement>('#billing-period-controls');
  const presetBtns = Array.from(
    dialog.querySelectorAll<HTMLButtonElement>('[data-billing-preset]'),
  );
  const dateFromInput = el<HTMLInputElement>('#billing-date-from');
  const dateToInput = el<HTMLInputElement>('#billing-date-to');
  const rangeErrorEl = el<HTMLParagraphElement>('#billing-range-error');

  const entriesSection = el<HTMLElement>('#billing-entries-section');
  const entriesCountEl = el<HTMLSpanElement>('#billing-entries-count');
  const entriesToggleBtn = el<HTMLButtonElement>('#billing-entries-toggle');
  const entriesListEl = el<HTMLDivElement>('#billing-entries-list');
  const entriesEmptyEl = el<HTMLParagraphElement>('#billing-entries-empty');
  const outsideWrap = el<HTMLDetailsElement>('#billing-outside-wrap');
  const outsideSummary = el<HTMLElement>('#billing-outside-summary');
  const outsideListEl = el<HTMLDivElement>('#billing-outside-list');

  const expensesSection = el<HTMLElement>('#billing-expenses-section');
  const expensesCountEl = el<HTMLSpanElement>('#billing-expenses-count');
  const expensesToggleBtn = el<HTMLButtonElement>('#billing-expenses-toggle');
  const expensesListEl = el<HTMLDivElement>('#billing-expenses-list');

  const groupSelect = el<HTMLSelectElement>('#billing-group-by');
  const currencySelect = el<HTMLSelectElement>('#billing-currency');

  const summaryHoursEl = el<HTMLDivElement>('#billing-summary-hours');
  const summaryExpensesEl = el<HTMLDivElement>('#billing-summary-expenses');
  const totalNetEl = el<HTMLElement>('#billing-total-net');
  const fxNoteEl = el<HTMLParagraphElement>('#billing-fx-note');

  // Populate currency options once.
  currencySelect.replaceChildren();
  for (const ccy of PROJECT_BILLING_CURRENCIES) {
    const opt = document.createElement('option');
    opt.value = ccy;
    opt.textContent = ccy;
    currencySelect.append(opt);
  }

  let activeProject: ExtendedTimeProject | null = null;
  let allEntries: TimeEntry[] = [];
  let allExpenses: RebillExpense[] = [];
  let selectedEntryIds = new Set<number>();
  let selectedExpenseIds = new Set<number>();
  let currentRange: BillingDateRange = { dateFrom: null, dateTo: null };
  let openGeneration = 0;
  let isSubmitting = false;

  function isRangeInvalid(): boolean {
    return Boolean(
      currentRange.dateFrom &&
        currentRange.dateTo &&
        currentRange.dateTo < currentRange.dateFrom,
    );
  }

  function updatePresetButtons(): void {
    const activePreset = detectActivePreset(currentRange);
    for (const btn of presetBtns) {
      const matches = btn.dataset.billingPreset === activePreset;
      btn.classList.toggle('is-active', matches);
      btn.setAttribute('aria-pressed', String(matches));
    }
  }

  function buildEntryRow(entry: TimeEntry): HTMLLabelElement {
    const checked = selectedEntryIds.has(entry.id);
    const row = document.createElement('label');
    row.className = checked ? 'billing-row' : 'billing-row is-unchecked';

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = checked;
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) {
        selectedEntryIds.add(entry.id);
      } else {
        selectedEntryIds.delete(entry.id);
      }
      row.classList.toggle('is-unchecked', !checkbox.checked);
      updateCountsAndSummary();
    });

    const main = document.createElement('div');
    main.className = 'billing-row-main';
    const top = document.createElement('div');
    top.className = 'billing-row-top';
    const dateSpan = document.createElement('span');
    dateSpan.className = 'billing-row-date';
    dateSpan.textContent = isoDate(entry.worked_on);
    const titleSpan = document.createElement('span');
    titleSpan.className = 'billing-row-title';
    titleSpan.dataset.noTranslate = '';
    titleSpan.textContent = entry.activity;
    top.append(dateSpan, titleSpan);
    main.append(top);
    if (entry.description) {
      const sub = document.createElement('span');
      sub.className = 'billing-row-sub';
      sub.dataset.noTranslate = '';
      sub.textContent = entry.description;
      main.append(sub);
    }

    const nums = document.createElement('div');
    nums.className = 'billing-row-nums';
    const amountSpan = document.createElement('span');
    amountSpan.className = 'billing-row-amount';
    amountSpan.textContent = kroner(entry.amount);
    const metaSpan = document.createElement('span');
    metaSpan.className = 'billing-row-meta';
    metaSpan.textContent = t(
      `${formatEntryDuration(entry, 'nb')} · ${kroner(entry.hourly_rate)}/t`,
      `${formatEntryDuration(entry, 'en')} · ${kroner(entry.hourly_rate)}/h`,
    );
    nums.append(amountSpan, metaSpan);

    row.append(checkbox, main, nums);
    return row;
  }

  function buildExpenseRow(exp: RebillExpense): HTMLLabelElement {
    const checked = selectedExpenseIds.has(exp.id);
    const row = document.createElement('label');
    row.className = checked ? 'billing-row' : 'billing-row is-unchecked';

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = checked;
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) {
        selectedExpenseIds.add(exp.id);
      } else {
        selectedExpenseIds.delete(exp.id);
      }
      row.classList.toggle('is-unchecked', !checkbox.checked);
      updateCountsAndSummary();
    });

    const main = document.createElement('div');
    main.className = 'billing-row-main';
    const top = document.createElement('div');
    top.className = 'billing-row-top';
    const dateSpan = document.createElement('span');
    dateSpan.className = 'billing-row-date';
    dateSpan.textContent = isoDate(exp.created_at);
    const titleSpan = document.createElement('span');
    titleSpan.className = 'billing-row-title';
    titleSpan.dataset.noTranslate = '';
    titleSpan.textContent = exp.description;
    top.append(dateSpan, titleSpan);
    main.append(top);

    const subParts: string[] = [];
    if (exp.transaction_pk !== null) {
      subParts.push(t(`Bilag #${exp.transaction_pk}`, `Voucher #${exp.transaction_pk}`));
    }
    const markupNum = Number(exp.markup_percent);
    if (Number.isFinite(markupNum) && markupNum > 0) {
      subParts.push(
        t(
          `+${formatDecimalInput(exp.markup_percent)} % påslag`,
          `+${formatDecimalInput(exp.markup_percent)}% markup`,
        ),
      );
    }
    if (subParts.length > 0) {
      const sub = document.createElement('span');
      sub.className = 'billing-row-sub';
      sub.textContent = subParts.join(' · ');
      main.append(sub);
    }

    const nums = document.createElement('div');
    nums.className = 'billing-row-nums';
    const amountSpan = document.createElement('span');
    amountSpan.className = 'billing-row-amount';
    amountSpan.textContent = kroner(exp.billable_amount);
    nums.append(amountSpan);

    row.append(checkbox, main, nums);
    return row;
  }

  function updateCountsAndSummary(): void {
    const groupBy = (groupSelect.value || 'aktivitet') as TimeInvoiceGroupBy;
    const preview = computeBillingPreview({
      entries: allEntries,
      selectedEntryIds,
      expenses: allExpenses,
      selectedExpenseIds,
      groupBy,
    });

    const { inRange } = partitionEntriesByRange(allEntries, currentRange);
    const inRangeSelected = inRange.filter((e) => selectedEntryIds.has(e.id)).length;
    entriesCountEl.textContent = t(
      `${preview.selectedEntryCount} av ${preview.totalEntryCount} valgt`,
      `${preview.selectedEntryCount} of ${preview.totalEntryCount} selected`,
    );
    const allInRangeChecked = inRange.length > 0 && inRangeSelected === inRange.length;
    entriesToggleBtn.textContent = allInRangeChecked
      ? t('Fjern alle', 'Deselect all')
      : t('Velg alle', 'Select all');
    show(entriesToggleBtn, inRange.length > 0);

    if (allExpenses.length > 0) {
      expensesCountEl.textContent = t(
        `${preview.selectedExpenseCount} av ${preview.totalExpenseCount} valgt`,
        `${preview.selectedExpenseCount} of ${preview.totalExpenseCount} selected`,
      );
      const allExpChecked = preview.selectedExpenseCount === allExpenses.length;
      expensesToggleBtn.textContent = allExpChecked
        ? t('Fjern alle', 'Deselect all')
        : t('Velg alle', 'Select all');
    }

    const durNb = formatDuration(preview.selectedDurationSeconds, 'nb');
    const durEn = formatDuration(preview.selectedDurationSeconds, 'en');
    summaryHoursEl.textContent = t(
      `Timer: ${durNb} (${preview.selectedEntryCount} ${preview.selectedEntryCount === 1 ? 'registrering' : 'registreringer'})`,
      `Hours: ${durEn} (${preview.selectedEntryCount} ${preview.selectedEntryCount === 1 ? 'entry' : 'entries'})`,
    );

    if (allExpenses.length > 0) {
      summaryExpensesEl.textContent = t(
        `Utlegg: ${preview.selectedExpenseCount} stk (${kroner(preview.expensesSubtotalNok)})`,
        `Outlays: ${preview.selectedExpenseCount} (${kroner(preview.expensesSubtotalNok)})`,
      );
      show(summaryExpensesEl, true);
    } else {
      show(summaryExpensesEl, false);
    }

    totalNetEl.textContent = kroner(preview.totalNetNok);

    const ccy = (currencySelect.value || 'NOK').toUpperCase();
    if (ccy !== 'NOK') {
      fxNoteEl.textContent = t(
        `Beløpet omregnes fra NOK til ${ccy} med Norges Banks midkurs når fakturautkastet opprettes.`,
        `Amounts are converted from NOK to ${ccy} using Norges Bank's exchange rate when the draft is created.`,
      );
      show(fxNoteEl, true);
    } else {
      show(fxNoteEl, false);
    }

    const rangeBad = isRangeInvalid();
    submitBtn.disabled = isSubmitting || rangeBad || !preview.canSubmit;
    submitBtn.textContent = isSubmitting
      ? t('Oppretter fakturautkast …', 'Creating invoice draft …')
      : t('Opprett fakturautkast', 'Create invoice draft');
  }

  function renderLists(): void {
    const rangeBad = isRangeInvalid();
    if (rangeBad) {
      rangeErrorEl.textContent = t(
        'Til-dato kan ikke være før fra-dato.',
        'End date cannot be earlier than start date.',
      );
      show(rangeErrorEl, true);
    } else {
      show(rangeErrorEl, false);
    }

    show(periodControls, allEntries.length > 0);
    show(entriesSection, allEntries.length > 0);

    if (allEntries.length > 0) {
      const { inRange, outsideRange } = rangeBad
        ? { inRange: [] as TimeEntry[], outsideRange: allEntries }
        : partitionEntriesByRange(allEntries, currentRange);

      entriesListEl.replaceChildren();
      for (const entry of inRange) {
        entriesListEl.append(buildEntryRow(entry));
      }
      show(entriesListEl, inRange.length > 0);

      if (inRange.length === 0) {
        entriesEmptyEl.textContent = rangeBad
          ? t('Juster datointervallet over.', 'Adjust the date range above.')
          : t(
              'Ingen ufakturerte timer i valgt periode.',
              'No unbilled hours in the selected period.',
            );
        show(entriesEmptyEl, true);
      } else {
        show(entriesEmptyEl, false);
      }

      if (outsideRange.length > 0 && !rangeBad) {
        const outsideSeconds = outsideRange.reduce(
          (acc, entry) => acc + durationSecondsFromEntry(entry),
          0,
        );
        outsideSummary.textContent = t(
          `${outsideRange.length} ${outsideRange.length === 1 ? 'registrering' : 'registreringer'} (${formatDuration(outsideSeconds, 'nb')}) utenfor valgt periode er utelatt – vis for å overstyre`,
          `${outsideRange.length} ${outsideRange.length === 1 ? 'entry' : 'entries'} (${formatDuration(outsideSeconds, 'en')}) outside the selected period excluded – show to override`,
        );
        outsideListEl.replaceChildren();
        for (const entry of outsideRange) {
          outsideListEl.append(buildEntryRow(entry));
        }
        show(outsideWrap, true);
      } else {
        outsideWrap.open = false;
        show(outsideWrap, false);
      }
    }

    show(expensesSection, allExpenses.length > 0);
    if (allExpenses.length > 0) {
      expensesListEl.replaceChildren();
      for (const exp of allExpenses) {
        expensesListEl.append(buildExpenseRow(exp));
      }
    }

    updatePresetButtons();
    updateCountsAndSummary();
  }

  function applyRangeSelection(nextRange: BillingDateRange): void {
    currentRange = nextRange;
    dateFromInput.value = nextRange.dateFrom ?? '';
    dateToInput.value = nextRange.dateTo ?? '';
    if (!isRangeInvalid()) {
      const { inRange } = partitionEntriesByRange(allEntries, currentRange);
      selectedEntryIds = new Set(inRange.map((e) => e.id));
    }
    renderLists();
  }

  for (const btn of presetBtns) {
    btn.addEventListener('click', () => {
      const preset = btn.dataset.billingPreset as BillingPeriodPreset;
      applyRangeSelection(computeBillingPeriodRange(preset));
    });
  }

  function handleDateInputChange(): void {
    applyRangeSelection({
      dateFrom: dateFromInput.value.trim() || null,
      dateTo: dateToInput.value.trim() || null,
    });
  }
  dateFromInput.addEventListener('change', handleDateInputChange);
  dateToInput.addEventListener('change', handleDateInputChange);

  entriesToggleBtn.addEventListener('click', () => {
    const { inRange } = partitionEntriesByRange(allEntries, currentRange);
    const allChecked = inRange.length > 0 && inRange.every((e) => selectedEntryIds.has(e.id));
    for (const entry of inRange) {
      if (allChecked) {
        selectedEntryIds.delete(entry.id);
      } else {
        selectedEntryIds.add(entry.id);
      }
    }
    renderLists();
  });

  expensesToggleBtn.addEventListener('click', () => {
    const allChecked =
      allExpenses.length > 0 && allExpenses.every((exp) => selectedExpenseIds.has(exp.id));
    if (allChecked) {
      selectedExpenseIds.clear();
    } else {
      selectedExpenseIds = new Set(allExpenses.map((exp) => exp.id));
    }
    renderLists();
  });

  groupSelect.addEventListener('change', updateCountsAndSummary);
  currencySelect.addEventListener('change', updateCountsAndSummary);

  function closeModal(): void {
    if (isSubmitting) return;
    dialog.close();
  }
  closeXBtn.addEventListener('click', closeModal);
  cancelBtn.addEventListener('click', closeModal);
  dialog.addEventListener('cancel', (event) => {
    if (isSubmitting) event.preventDefault();
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) closeModal();
  });
  dialog.addEventListener('close', () => {
    openGeneration += 1;
    activeProject = null;
    allEntries = [];
    allExpenses = [];
    selectedEntryIds = new Set();
    selectedExpenseIds = new Set();
    isSubmitting = false;
    setStatus(statusEl, '');
  });

  const mayWrite = (): boolean => (options.canWrite ? options.canWrite() : true);

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite() || !activeProject || isSubmitting || isRangeInvalid()) return;
    const entryIds = allEntries.filter((e) => selectedEntryIds.has(e.id)).map((e) => e.id);
    const expenseIds = allExpenses.filter((x) => selectedExpenseIds.has(x.id)).map((x) => x.id);
    if (entryIds.length === 0 && expenseIds.length === 0) return;

    setStatus(statusEl, '');
    isSubmitting = true;
    cancelBtn.disabled = true;
    closeXBtn.disabled = true;
    updateCountsAndSummary();

    const projectId = activeProject.id;
    const groupBy = (groupSelect.value || 'aktivitet') as TimeInvoiceGroupBy;
    const currencyCode = currencySelect.value || 'NOK';

    void billTimeProject(options.getCompanyId(), projectId, {
      group_by: groupBy,
      currency_code: currencyCode,
      entry_ids: entryIds,
      expense_ids: expenseIds,
      include_expenses: expenseIds.length > 0,
    })
      .then(async (result) => {
        isSubmitting = false;
        cancelBtn.disabled = false;
        closeXBtn.disabled = false;
        dialog.close();
        await options.onBilled(result);
      })
      .catch((error: unknown) => {
        isSubmitting = false;
        cancelBtn.disabled = false;
        closeXBtn.disabled = false;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke opprette fakturautkast.', 'Could not create invoice draft.'),
        );
        updateCountsAndSummary();
      });
  });

  function updateSubtitle(): void {
    if (!activeProject) return;
    const projSpan = document.createElement('span');
    projSpan.dataset.noTranslate = '';
    projSpan.textContent = `${activeProject.code} ${activeProject.name}`;
    if (activeProject.party_name) {
      const custSpan = document.createElement('span');
      custSpan.dataset.noTranslate = '';
      custSpan.textContent = activeProject.party_name;
      subtitle.replaceChildren(
        projSpan,
        document.createTextNode(t(' · Kunde: ', ' · Customer: ')),
        custSpan,
      );
    } else {
      subtitle.replaceChildren(
        projSpan,
        document.createTextNode(t(' · Ingen kunde valgt', ' · No customer selected')),
      );
    }
  }

  async function open(
    project: ExtendedTimeProject,
    initialOptions: { groupBy: TimeInvoiceGroupBy; currencyCode: string },
  ): Promise<void> {
    if (!mayWrite()) return;
    const gen = ++openGeneration;
    activeProject = project;
    allEntries = [];
    allExpenses = [];
    selectedEntryIds = new Set();
    selectedExpenseIds = new Set();
    currentRange = { dateFrom: null, dateTo: null };
    dateFromInput.value = '';
    dateToInput.value = '';
    outsideWrap.open = false;
    groupSelect.value = initialOptions.groupBy;
    currencySelect.value = initialOptions.currencyCode || 'NOK';
    isSubmitting = false;
    cancelBtn.disabled = false;
    closeXBtn.disabled = false;
    submitBtn.disabled = true;
    submitBtn.textContent = t('Opprett fakturautkast', 'Create invoice draft');

    updateSubtitle();
    setStatus(statusEl, '');
    loadingBox.replaceChildren(
      createLoaderElement({
        variant: 'inline',
        size: 40,
        label: t(
          'Henter ufakturerte timer og utlegg …',
          'Loading unbilled hours and outlays …',
        ),
      }),
    );
    show(loadingBox, true);
    show(bodyEl, false);
    if (!dialog.open) {
      dialog.showModal();
    }

    try {
      const companyId = options.getCompanyId();
      const [freshEntries, freshExpenses] = await Promise.all([
        listTimeEntries(companyId, {
          projectId: project.id,
          unbilledOnly: true,
          billableOnly: true,
        }),
        listRebillExpenses(companyId, {
          projectId: project.id,
          unbilledOnly: true,
        }),
      ]);
      if (gen !== openGeneration || !dialog.open) return;

      allEntries = freshEntries;
      allExpenses = freshExpenses;
      selectedEntryIds = new Set(freshEntries.map((e) => e.id));
      selectedExpenseIds = new Set(freshExpenses.map((x) => x.id));

      show(loadingBox, false);
      if (allEntries.length === 0 && allExpenses.length === 0) {
        setStatus(
          statusEl,
          t(
            'Ingen ufakturerte fakturerbare timer eller utlegg å fakturere på dette prosjektet.',
            'No unbilled billable hours or outlays left to invoice on this project.',
          ),
        );
        show(bodyEl, false);
        submitBtn.disabled = true;
        return;
      }

      show(bodyEl, true);
      renderLists();
    } catch (error: unknown) {
      if (gen !== openGeneration || !dialog.open) return;
      show(loadingBox, false);
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke hente ufakturerte timer og utlegg.',
              'Could not load unbilled hours and outlays.',
            ),
      );
    }
  }

  return {
    open: (project, initialOptions) => {
      void open(project, initialOptions);
    },
    rerenderLanguage: () => {
      if (!dialog.open || !activeProject) return;
      updateSubtitle();
      if (!bodyEl.hidden) renderLists();
    },
  };
}
