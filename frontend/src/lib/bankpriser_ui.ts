/**
 * Client-side interaction controller for `/bankpriser/`:
 * - Native `<dialog>` bank detail & hidden-fees popup (prev/next + focus return)
 * - Live table column sorting + synced mobile sort selector
 * - Lightweight filter pills (all / KID & OCR / 0 kr setup)
 *
 * Visibility is strictly controlled through the `hidden` attribute (`show()`).
 */

import { banker } from '../data/bankpriser';
import {
  compareBanks,
  matchesBankFilter,
  type BankFilter,
  type BankSortKey,
  type SortDirection,
} from './bankpriser';
import { show } from './dom';
import { LANG_EVENT, t } from './i18n';

const banksById = new Map(banker.map((b) => [b.id, b]));

function isSortKey(value: string | undefined): value is BankSortKey {
  return (
    value === 'api' ||
    value === 'nettbank' ||
    value === 'oppstart' ||
    value === 'ocr' ||
    value === 'gebyr' ||
    value === 'navn'
  );
}

function isFilter(value: string | undefined): value is BankFilter {
  return value === 'alle' || value === 'kid' || value === 'gratis-oppstart';
}

export function initBankpriserPage(): void {
  const tbody = document.querySelector<HTMLTableSectionElement>('#bank-table-body');
  const dialog = document.querySelector<HTMLDialogElement>('#bank-detaljer-dialog');
  const apiDialog = document.querySelector<HTMLDialogElement>('#api-forklaring-dialog');
  if (!tbody || !dialog) return;

  const filterButtons = Array.from(
    document.querySelectorAll<HTMLButtonElement>('[data-bank-filter]'),
  );
  const sortButtons = Array.from(
    document.querySelectorAll<HTMLButtonElement>('[data-sort-key]'),
  );
  const mobileSortSelect = document.querySelector<HTMLSelectElement>('#bank-sort-select');
  const countEl = document.querySelector<HTMLElement>('#bank-result-count');
  const panels = Array.from(dialog.querySelectorAll<HTMLElement>('[data-bank-panel]'));
  const prevBtn = dialog.querySelector<HTMLButtonElement>('#bank-modal-prev');
  const nextBtn = dialog.querySelector<HTMLButtonElement>('#bank-modal-next');
  const closeFooterBtn = dialog.querySelector<HTMLButtonElement>('#bank-modal-close-foot');

  let activeFilter: BankFilter = 'alle';
  let sortKey: BankSortKey = 'api';
  let sortDir: SortDirection = 'asc';
  let activeBankId: string | null = null;
  let lastTrigger: HTMLElement | null = null;
  let lastApiTrigger: HTMLElement | null = null;

  function visibleBankIds(): string[] {
    return Array.from(tbody!.querySelectorAll<HTMLTableRowElement>('tr[data-bank-id]'))
      .filter((row) => !row.hidden)
      .map((row) => row.dataset.bankId ?? '')
      .filter((id) => id !== '');
  }

  function renderCount(): void {
    if (!countEl) return;
    const total = banker.length;
    const shown = visibleBankIds().length;
    countEl.textContent = t(
      `Viser ${shown} av ${total} banker`,
      `Showing ${shown} of ${total} banks`,
    );
  }

  function updateSortUi(): void {
    for (const btn of sortButtons) {
      const th = btn.closest('th');
      if (!th) continue;
      if (btn.dataset.sortKey === sortKey) {
        th.setAttribute('aria-sort', sortDir === 'asc' ? 'ascending' : 'descending');
      } else {
        th.setAttribute('aria-sort', 'none');
      }
    }
    if (mobileSortSelect && mobileSortSelect.value !== sortKey) {
      mobileSortSelect.value = sortKey;
    }
  }

  function applySortAndFilter(): void {
    const rows = Array.from(tbody!.querySelectorAll<HTMLTableRowElement>('tr[data-bank-id]'));
    rows.sort((ra, rb) => {
      const ba = banksById.get(ra.dataset.bankId ?? '');
      const bb = banksById.get(rb.dataset.bankId ?? '');
      if (!ba || !bb) return 0;
      return compareBanks(ba, bb, sortKey, sortDir);
    });

    for (const row of rows) {
      const bank = banksById.get(row.dataset.bankId ?? '');
      show(row, bank ? matchesBankFilter(bank, activeFilter) : true);
      tbody!.appendChild(row);
    }

    for (const btn of filterButtons) {
      btn.setAttribute('aria-pressed', btn.dataset.bankFilter === activeFilter ? 'true' : 'false');
    }

    updateSortUi();
    renderCount();
  }

  function syncModalNav(): void {
    if (!prevBtn || !nextBtn || !activeBankId) return;
    const ids = visibleBankIds();
    const idx = ids.indexOf(activeBankId);
    const hasMultiple = ids.length > 1 && idx >= 0;
    prevBtn.disabled = !hasMultiple;
    nextBtn.disabled = !hasMultiple;
  }

  function showBankPanel(bankId: string): void {
    activeBankId = bankId;
    let matchedTitleId: string | null = null;
    for (const panel of panels) {
      const match = panel.dataset.bankPanel === bankId;
      show(panel, match);
      if (match) {
        const body = panel.querySelector<HTMLElement>('.bank-modal-body');
        if (body) body.scrollTop = 0;
        const heading = panel.querySelector<HTMLElement>('.bank-modal-title');
        if (heading) {
          if (!heading.id) heading.id = `bank-modal-title-${bankId}`;
          matchedTitleId = heading.id;
        }
      }
    }
    if (matchedTitleId) {
      dialog!.setAttribute('aria-labelledby', matchedTitleId);
    } else {
      dialog!.removeAttribute('aria-labelledby');
    }
    syncModalNav();
  }

  function openBankModal(bankId: string, trigger: HTMLElement | null): void {
    if (!banksById.has(bankId)) return;
    lastTrigger = trigger;
    showBankPanel(bankId);
    if (!dialog!.open) {
      dialog!.showModal();
    }
    const activePanel = panels.find((panel) => panel.dataset.bankPanel === bankId);
    const activeClose = activePanel?.querySelector<HTMLButtonElement>('[data-modal-close]');
    activeClose?.focus();
  }

  function stepModal(delta: -1 | 1): void {
    if (!activeBankId) return;
    const ids = visibleBankIds();
    const idx = ids.indexOf(activeBankId);
    if (idx < 0 || ids.length < 2) return;
    const nextId = ids[(idx + delta + ids.length) % ids.length];
    if (nextId) showBankPanel(nextId);
  }

  // Open modal triggers
  tbody.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const btn = target.closest<HTMLButtonElement>('[data-open-bank]');
    if (!btn) return;
    const id = btn.dataset.openBank;
    if (id) openBankModal(id, btn);
  });

  // Close buttons inside panels + footer
  dialog.addEventListener('click', (event) => {
    const target = event.target;
    if (target === dialog) {
      // Backdrop click outside dialog surface
      dialog.close();
      return;
    }
    if (target instanceof Element && target.closest('[data-modal-close]')) {
      dialog.close();
    }
  });

  // Open API explanation modal from any "Ikke nødvendig" pill (table or bank modal)
  if (apiDialog) {
    const openApiModal = (trigger: HTMLElement | null): void => {
      lastApiTrigger = trigger;
      if (!apiDialog.open) {
        apiDialog.showModal();
      }
      apiDialog.querySelector<HTMLButtonElement>('[data-api-modal-close]')?.focus();
    };

    document.addEventListener('click', (event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const btn = target.closest<HTMLButtonElement>('[data-open-api-info]');
      if (!btn) return;
      openApiModal(btn);
    });

    apiDialog.addEventListener('click', (event) => {
      const target = event.target;
      if (target === apiDialog) {
        apiDialog.close();
        return;
      }
      if (target instanceof Element && target.closest('[data-api-modal-close]')) {
        apiDialog.close();
      }
    });

    apiDialog.addEventListener('close', () => {
      if (lastApiTrigger && document.contains(lastApiTrigger)) {
        lastApiTrigger.focus();
      }
      lastApiTrigger = null;
    });
  }

  closeFooterBtn?.addEventListener('click', () => dialog.close());
  prevBtn?.addEventListener('click', () => stepModal(-1));
  nextBtn?.addEventListener('click', () => stepModal(1));

  dialog.addEventListener('close', () => {
    activeBankId = null;
    dialog.removeAttribute('aria-labelledby');
    for (const panel of panels) show(panel, false);
    if (lastTrigger && document.contains(lastTrigger)) {
      lastTrigger.focus();
    }
    lastTrigger = null;
  });

  // Filter buttons
  for (const btn of filterButtons) {
    btn.addEventListener('click', () => {
      const next = btn.dataset.bankFilter;
      if (!isFilter(next)) return;
      activeFilter = next;
      applySortAndFilter();
    });
  }

  // Column header sort buttons
  for (const btn of sortButtons) {
    btn.addEventListener('click', () => {
      const nextKey = btn.dataset.sortKey;
      if (!isSortKey(nextKey)) return;
      if (sortKey === nextKey) {
        sortDir = sortDir === 'asc' ? 'desc' : 'asc';
      } else {
        sortKey = nextKey;
        sortDir = 'asc';
      }
      applySortAndFilter();
    });
  }

  // Mobile sort select
  mobileSortSelect?.addEventListener('change', () => {
    const nextKey = mobileSortSelect.value;
    if (!isSortKey(nextKey)) return;
    sortKey = nextKey;
    sortDir = 'asc';
    applySortAndFilter();
  });

  // Keep live count synced if visitor switches NB/EN
  document.addEventListener(LANG_EVENT, () => renderCount());

  updateSortUi();
  renderCount();
}
