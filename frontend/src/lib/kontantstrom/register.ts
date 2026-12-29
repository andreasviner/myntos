import {
  ApiError,
  editCashFlow,
  listCashFlow,
  type CashFlowListFilter,
} from '../api';
import { namesAuthors } from '../authors';
import { parseActionHashId } from '../autopost';
import {
  buildTaxCodeEditPayload,
  foldCorrections,
  isBulkVatEditable,
  terminDateRange,
  vouchersIn,
  type RegisterRow,
} from '../corrections';
import { el, setStatus, show } from '../dom';
import { canInCompany } from '../session';
import { fillTaxSelect, narrowTaxSelect, taxCodeHint } from '../taxcodes';
import { createRegisterPageLoader } from './register_loader';
import { createRegisterRowRenderer } from './register_rows';
import type { KontantstromContext } from './state';

const REGISTER_PAGE_SIZE = 200;

export interface RegisterController {
  populateFilterYears(): void;
  populateFilterParties(): void;
  isRegisterFiltered(): boolean;
  loadRegisterPage(append: boolean, freshId?: number): Promise<RegisterRow[]>;
  focusRegisterEntry(voucherId: number): boolean;
  focusHashEntry(): void;
}

export function createRegister(ctx: KontantstromContext): RegisterController {
  const registerHead = el('#register-head');
  const registerFiltersForm = el<HTMLFormElement>('#register-filters');
  const filterYear = el<HTMLSelectElement>('#filter-year');
  const filterPeriod = el<HTMLSelectElement>('#filter-period');
  const filterCustomDates = el('#filter-custom-dates');
  const filterFra = el<HTMLInputElement>('#filter-fra');
  const filterTil = el<HTMLInputElement>('#filter-til');
  const filterDirection = el<HTMLSelectElement>('#filter-direction');
  const filterParty = el<HTMLSelectElement>('#filter-party');
  const filterSearch = el<HTMLInputElement>('#filter-search');
  const filterReset = el<HTMLButtonElement>('#filter-reset');
  const registerFooter = el('#register-footer');
  const registerShowing = el('#register-showing');
  const registerMoreBtn = el<HTMLButtonElement>('#register-more');
  const entriesEmptyText = el('#entries-empty-text');
  const bulkVatToggle = el<HTMLButtonElement>('#bulk-vat-toggle');
  const bulkVatBar = el('#bulk-vat-bar');
  const bulkVatSelect = el<HTMLSelectElement>('#bulk-vat-select');
  const bulkVatCount = el('#bulk-vat-count');
  const bulkVatApply = el<HTMLButtonElement>('#bulk-vat-apply');
  const bulkVatCancel = el<HTMLButtonElement>('#bulk-vat-cancel');
  const bulkVatHint = el('#bulk-vat-hint');
  const bulkVatStatus = el<HTMLParagraphElement>('#bulk-vat-status');

  function syncBulkVatHint(): void {
    const hint = taxCodeHint(bulkVatSelect.value);
    bulkVatHint.textContent = hint ?? '';
    show(bulkVatHint, hint !== null);
  }

  function syncBulkVatControls(): void {
    const n = ctx.bulkVatSelected.size;
    bulkVatCount.textContent = `${n} valgt`;
    bulkVatApply.disabled = n === 0 || bulkVatSelect.value === '';
  }

  const rowRenderer = createRegisterRowRenderer(ctx, syncBulkVatControls);

  function setBulkVatMode(active: boolean): void {
    ctx.bulkVatMode = active;
    ctx.bulkVatSelected.clear();
    show(bulkVatBar, active);
    bulkVatToggle.setAttribute('aria-expanded', String(active));
    setStatus(bulkVatStatus, '');
    if (active) {
      fillTaxSelect(bulkVatSelect, ctx.catalogue.tax_codes);
      narrowTaxSelect(bulkVatSelect, 'ut');
      if ([...bulkVatSelect.options].some((opt) => opt.value === '86')) {
        bulkVatSelect.value = '86';
      }
      syncBulkVatHint();
    }
    syncBulkVatControls();
    renderEntries(ctx.currentRows);
  }

  bulkVatSelect.addEventListener('change', () => {
    syncBulkVatHint();
    syncBulkVatControls();
  });
  bulkVatToggle.addEventListener('click', () => setBulkVatMode(!ctx.bulkVatMode));
  bulkVatCancel.addEventListener('click', () => setBulkVatMode(false));

  let bulkVatRunning = false;
  bulkVatApply.addEventListener('click', () => {
    if (bulkVatRunning || !canInCompany(ctx.company, 'ledger:write')) return;
    const targetCode = bulkVatSelect.value;
    if (!targetCode || ctx.bulkVatSelected.size === 0) return;
    const targets = ctx.currentRows
      .map((row) => row.lead)
      .filter((entry) => ctx.bulkVatSelected.has(entry.id) && isBulkVatEditable(entry));
    if (targets.length === 0) return;

    bulkVatRunning = true;
    bulkVatApply.disabled = true;
    bulkVatCancel.disabled = true;
    setStatus(bulkVatStatus, '');
    void (async () => {
      let updated = 0;
      let skipped = 0;
      let firstError: string | null = null;
      for (const [index, entry] of targets.entries()) {
        bulkVatApply.textContent = `Endrer mva-kode … ${index + 1} av ${targets.length}`;
        if (entry.tax_code === targetCode) {
          skipped += 1;
          continue;
        }
        try {
          await editCashFlow(ctx.company.id, entry.id, buildTaxCodeEditPayload(entry, targetCode));
          updated += 1;
        } catch (error: unknown) {
          if (firstError === null) {
            firstError =
              error instanceof ApiError
                ? `${entry.voucher_no}: ${error.message}`
                : `${entry.voucher_no}: klarte ikke å endre mva-kode.`;
          }
        }
      }
      ctx.bulkVatSelected.clear();
      await ctx.actions.refresh();
      if (firstError !== null) {
        const prefix =
          updated > 0 ? `Oppdaterte ${updated} av ${targets.length} betalinger. ` : '';
        setStatus(bulkVatStatus, `${prefix}${firstError}`);
      } else if (updated === 0 && skipped > 0) {
        setStatus(
          bulkVatStatus,
          `Alle de valgte betalingene hadde allerede mva-kode ${targetCode}.`,
          'ok',
        );
      } else {
        const noun = updated === 1 ? 'betaling' : 'betalinger';
        setStatus(
          ctx.pageStatus,
          `Endret mva-kode til ${targetCode} på ${updated} ${noun}.`,
          'ok',
        );
        setBulkVatMode(false);
      }
    })().finally(() => {
      bulkVatRunning = false;
      bulkVatApply.textContent = 'Endre mva-kode på valgte';
      bulkVatCancel.disabled = false;
      syncBulkVatControls();
    });
  });

  function renderEntries(rows: RegisterRow[], freshId?: number): void {
    ctx.currentRows = rows;
    // Over alle bilagene, også de som ligger sammenslått under en retting: en
    // føring en kollega rettet er nettopp et register med to hender i.
    ctx.marksAuthor = namesAuthors(rows.flatMap(vouchersIn));
    ctx.previewUrls.revokeAll();
    rowRenderer.resetObservers();
    ctx.entryFocusers.clear();
    ctx.body.replaceChildren();
    for (const row of rows) {
      if (row.history.length === 0) {
        const rendered = rowRenderer.renderEntry(
          row.lead,
          false,
          row.lead.attachments,
          freshId,
        );
        ctx.entryFocusers.set(row.lead.id, () => {
          rendered.setDetail(true);
          return rendered.row;
        });
        ctx.body.append(...rendered.rows);
      } else {
        ctx.body.append(...rowRenderer.renderFolded(row, freshId));
      }
    }
    const hasEditable = rows.some((row) => isBulkVatEditable(row.lead));
    const filtered = isRegisterFiltered();
    const showChrome = ctx.companyHasAnyEntries || rows.length > 0 || filtered;
    show(registerHead, showChrome);
    show(registerFiltersForm, showChrome);
    show(filterReset, filtered);
    show(bulkVatToggle, ctx.mayWrite && hasEditable);
    if (!hasEditable && ctx.bulkVatMode) {
      ctx.bulkVatMode = false;
      ctx.bulkVatSelected.clear();
      show(bulkVatBar, false);
    }
    entriesEmptyText.textContent = filtered
      ? 'Ingen betalinger matcher filteret.'
      : 'Ingen føringer ennå. Registrer den første betalingen i skjemaet.';
    show(el('#entries-empty'), rows.length === 0);
    if (rows.length > 0) {
      const noun = rows.length === 1 ? 'betaling' : 'betalinger';
      registerShowing.textContent = ctx.hasMoreEntries
        ? `Viser ${rows.length} ${noun} (flere finnes)`
        : `Viser ${rows.length} ${noun}`;
      show(registerMoreBtn, ctx.hasMoreEntries);
      show(registerFooter, true);
    } else {
      show(registerFooter, false);
    }
    if (ctx.duplicateGroups.length > 0) ctx.actions.refreshDuplicateWarning();
  }

  function populateFilterYears(): void {
    const currentYear = new Date().getFullYear();
    const firstYear = Math.min(ctx.company.first_financial_year ?? currentYear, currentYear);
    const prev = filterYear.value;
    filterYear.replaceChildren(new Option('Alle år', ''));
    for (let y = currentYear; y >= firstYear; y -= 1) {
      filterYear.append(new Option(String(y), String(y)));
    }
    if (prev && [...filterYear.options].some((o) => o.value === prev)) {
      filterYear.value = prev;
    }
  }

  function populateFilterParties(): void {
    const prev = filterParty.value;
    filterParty.replaceChildren(new Option('Alle motparter', ''));
    const sorted = [...ctx.parties].sort((a, b) => a.name.localeCompare(b.name, 'nb'));
    for (const party of sorted) {
      filterParty.append(new Option(party.name, String(party.id)));
    }
    if (prev && [...filterParty.options].some((o) => o.value === prev)) {
      filterParty.value = prev;
    }
  }

  function isRegisterFiltered(): boolean {
    return (
      filterYear.value !== '' ||
      filterPeriod.value !== '' ||
      filterDirection.value !== '' ||
      filterParty.value !== '' ||
      filterSearch.value.trim() !== '' ||
      filterFra.value !== '' ||
      filterTil.value !== ''
    );
  }

  function currentRegisterFilter(offset = 0): CashFlowListFilter {
    const filter: CashFlowListFilter = {
      limit: REGISTER_PAGE_SIZE,
      offset,
    };
    const yearVal = filterYear.value ? Number(filterYear.value) : undefined;
    const periodVal = filterPeriod.value;
    if (periodVal !== '' && periodVal !== 'custom') {
      const terminYear = yearVal ?? new Date().getFullYear();
      const range = terminDateRange(terminYear, Number(periodVal));
      if (range !== null) {
        filter.fra = range.fra;
        filter.til = range.til;
      }
    } else {
      if (yearVal !== undefined) filter.financial_year = yearVal;
      if (periodVal === 'custom') {
        if (filterFra.value) filter.fra = filterFra.value;
        if (filterTil.value) filter.til = filterTil.value;
      }
    }
    if (filterDirection.value === 'inn' || filterDirection.value === 'ut') {
      filter.direction = filterDirection.value;
    }
    if (filterParty.value) {
      const pid = Number(filterParty.value);
      if (Number.isInteger(pid) && pid > 0) filter.party_id = pid;
    }
    const q = filterSearch.value.trim();
    if (q !== '') filter.sok = q;
    return filter;
  }

  let appliedFilter: Omit<CashFlowListFilter, 'offset'> | null = null;

  const pageLoader = createRegisterPageLoader({
    fetchEntries: (offset) => {
      if (offset === 0 || appliedFilter === null) {
        const { offset: _ignored, ...snapshot } = currentRegisterFilter(0);
        appliedFilter = snapshot;
      }
      return listCashFlow(ctx.company.id, { ...appliedFilter, offset });
    },
    getLoadedEntries: () => ctx.loadedRawEntries,
    onLoaded: (entries, append, freshId) => {
      ctx.hasMoreEntries = entries.length === REGISTER_PAGE_SIZE;
      if (append) {
        const seen = new Set(ctx.loadedRawEntries.map((item) => item.id));
        ctx.loadedRawEntries = [
          ...ctx.loadedRawEntries,
          ...entries.filter((item) => !seen.has(item.id)),
        ];
      } else {
        ctx.loadedRawEntries = entries;
      }
      if (!isRegisterFiltered() && ctx.loadedRawEntries.length > 0) {
        ctx.companyHasAnyEntries = true;
      }
      const rows = foldCorrections(ctx.loadedRawEntries);
      renderEntries(rows, freshId);
      return rows;
    },
    getCurrentRows: () => ctx.currentRows,
    onError: (message) => setStatus(ctx.pageStatus, message),
    onClearError: () => setStatus(ctx.pageStatus, ''),
  });

  function loadRegisterPage(append: boolean, freshId?: number): Promise<RegisterRow[]> {
    if (!append) registerMoreBtn.disabled = false;
    return pageLoader.load(append, { freshId, surfaceError: false });
  }

  function reloadRegisterFromFilter(append: boolean): Promise<RegisterRow[]> {
    if (!append) registerMoreBtn.disabled = false;
    return pageLoader.load(append, { surfaceError: true });
  }

  filterPeriod.addEventListener('change', () => {
    const isCustom = filterPeriod.value === 'custom';
    show(filterCustomDates, isCustom);
    if (filterPeriod.value !== '' && !isCustom && filterYear.value === '') {
      const activeYr = String(new Date().getFullYear());
      if ([...filterYear.options].some((o) => o.value === activeYr)) {
        filterYear.value = activeYr;
      }
    }
    if (!isCustom) {
      filterFra.value = '';
      filterTil.value = '';
      void reloadRegisterFromFilter(false);
    }
  });

  for (const select of [filterYear, filterDirection, filterParty]) {
    select.addEventListener('change', () => {
      void reloadRegisterFromFilter(false);
    });
  }

  registerFiltersForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void reloadRegisterFromFilter(false);
  });

  filterReset.addEventListener('click', () => {
    filterYear.value = '';
    filterPeriod.value = '';
    filterFra.value = '';
    filterTil.value = '';
    filterDirection.value = '';
    filterParty.value = '';
    filterSearch.value = '';
    show(filterCustomDates, false);
    void reloadRegisterFromFilter(false);
  });

  let appendSeq = 0;
  registerMoreBtn.addEventListener('click', () => {
    const seq = ++appendSeq;
    registerMoreBtn.disabled = true;
    void reloadRegisterFromFilter(true).finally(() => {
      if (seq === appendSeq) registerMoreBtn.disabled = false;
    });
  });

  function focusRegisterEntry(voucherId: number): boolean {
    const opener = ctx.entryFocusers.get(voucherId);
    const row =
      opener !== undefined
        ? opener()
        : ctx.body.querySelector<HTMLTableRowElement>(`tr[data-entry-id="${voucherId}"]`);
    if (row === null) return false;
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    // Start markeringen på nytt så øyet treffer riktig rad i registeret.
    delete row.dataset.fresh;
    void row.offsetWidth;
    row.dataset.fresh = 'true';
    return true;
  }

  function focusHashEntry(): void {
    const targetId = parseActionHashId(window.location.hash, 'bilag');
    if (targetId === null) return;
    for (const prev of ctx.body.querySelectorAll<HTMLTableRowElement>(
      'tr[data-focused="true"]',
    )) {
      delete prev.dataset.focused;
    }
    const opener = ctx.entryFocusers.get(targetId);
    if (opener === undefined) return;
    const targetRow = opener();
    targetRow.dataset.focused = 'true';
    const detailRow = targetRow.nextElementSibling;
    const firstToggle = detailRow?.querySelector<HTMLButtonElement>('[data-doc-preview-toggle]');
    if (
      firstToggle !== null &&
      firstToggle !== undefined &&
      firstToggle.getAttribute('aria-expanded') === 'false'
    ) {
      firstToggle.click();
    }
    targetRow.scrollIntoView({ behavior: 'auto', block: 'center' });
  }

  return {
    populateFilterYears,
    populateFilterParties,
    isRegisterFiltered,
    loadRegisterPage,
    focusRegisterEntry,
    focusHashEntry,
  };
}
