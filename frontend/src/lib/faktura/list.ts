/**
 * Invoice list filtering, sorting, server search, row rendering, open-row state, and pagination.
 */
import { listFaktura, type Faktura } from '../api';
import { createRequestSequence, type RequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { canOpenInvoiceDetail, listRowShortcuts } from '../faktura-detail';
import {
  applyHideCredited,
  applyStatusFilter,
  applyTypeFilter,
  availableInvoiceYears,
  buildServerListQuery,
  countByStatus,
  DEFAULT_FAKTURA_FILTER,
  filterInvoices,
  hasActiveFilters,
  nextSortState,
  saveFakturaListState,
  sortInvoices,
  type FakturaSortColumn,
  type FakturaStatusFilter,
  type FakturaTypeFilter,
} from '../faktura-filter';
import { isoDate } from '../format';
import { t } from '../i18n';
import { sendable } from '../peppol';
import { button, cell, createRowChevron, revealPanelBelowList } from './dom';
import { createDownloadButton, downloadFakturaPdf } from './downloads';
import {
  LIST_PAGE_LIMIT,
  formatMoney,
  localizedSendAgainLabel,
  localizedSendLabel,
  localizedSortColumnLabel,
  rowOpenAriaLabel,
  statusCell,
} from './labels';
import type { FakturaContext } from './state';

export function syncSortHeaders(ctx: FakturaContext): void {
  for (const th of ctx.dom.listSortHeaders) {
    const col = th.dataset.sortTh as FakturaSortColumn | undefined;
    if (col !== undefined && ctx.state.listSort.column === col) {
      th.setAttribute('aria-sort', ctx.state.listSort.direction === 'asc' ? 'ascending' : 'descending');
    } else {
      th.removeAttribute('aria-sort');
    }
  }
}

export function announceSort(ctx: FakturaContext): void {
  if (ctx.state.listSort.column === null) {
    ctx.dom.listSortStatus.textContent = t(
      'Sortert etter standard rekkefølge',
      'Sorted in default order',
    );
    return;
  }
  const label = localizedSortColumnLabel(ctx.state.listSort.column);
  const dirLabel =
    ctx.state.listSort.direction === 'asc' ? t('stigende', 'ascending') : t('synkende', 'descending');
  ctx.dom.listSortStatus.textContent = t(
    `Sortert etter ${label}, ${dirLabel}`,
    `Sorted by ${label}, ${dirLabel}`,
  );
}

export function persistListState(ctx: FakturaContext): void {
  if (ctx.state.company === undefined) return;
  saveFakturaListState(ctx.state.company.id, ctx.state.listFilter, ctx.state.listSort);
}

export function resetListFilters(ctx: FakturaContext): void {
  if (ctx.state.serverSearchTimer !== null) {
    clearTimeout(ctx.state.serverSearchTimer);
    ctx.state.serverSearchTimer = null;
  }
  ctx.state.serverSearchSeq += 1;
  ctx.state.listFilter = { ...DEFAULT_FAKTURA_FILTER };
  ctx.state.serverSearchDocs = null;
  ctx.state.serverSearchHasMore = false;
  ctx.dom.listSearchInput.value = '';
  ctx.dom.listTypeFilter.value = 'alle';
  ctx.dom.listYearFilter.value = '';
  ctx.dom.listHideCreditedInput.checked = false;
  ctx.dom.listTableWrap.scrollTop = 0;
  persistListState(ctx);
  render(ctx, ctx.state.documents);
}

export function syncFilterControls(ctx: FakturaContext, allDocs: Faktura[]): void {
  const counts = countByStatus(allDocs);
  for (const pill of ctx.dom.listStatusPills) {
    const key = pill.dataset.listStatus as FakturaStatusFilter;
    pill.setAttribute('aria-pressed', String(ctx.state.listFilter.status === key));
    const badge = pill.querySelector<HTMLSpanElement>('[data-status-count]');
    if (badge !== null) {
      const count = counts[key];
      badge.textContent = count > 0 ? String(count) : '';
    }
  }

  const hasCreditNotes = allDocs.some((doc) => doc.document_type === 'kreditnota');
  show(ctx.dom.listTypeFilter, hasCreditNotes || ctx.state.listFilter.type !== 'alle');
  if (ctx.dom.listTypeFilter.value !== ctx.state.listFilter.type) {
    ctx.dom.listTypeFilter.value = ctx.state.listFilter.type;
  }

  const hasCreditedDocs = counts.kreditert > 0;
  show(ctx.dom.listHideCreditedWrap, hasCreditedDocs || ctx.state.listFilter.hideCredited);
  ctx.dom.listHideCreditedInput.checked = ctx.state.listFilter.hideCredited;
  ctx.dom.listHideCreditedWrap.dataset.active = String(ctx.state.listFilter.hideCredited);

  const yearSet = new Set(availableInvoiceYears(allDocs));
  if (ctx.state.listHasMore && ctx.state.company !== undefined) {
    const currentYr = new Date().getFullYear();
    const firstYr = Math.min(ctx.state.company.first_financial_year ?? currentYr, currentYr);
    for (let y = currentYr; y >= firstYr; y -= 1) yearSet.add(String(y));
  }
  const years = Array.from(yearSet).sort((a, b) => b.localeCompare(a));
  const existingYears = [...ctx.dom.listYearFilter.options].slice(1).map((opt) => opt.value);
  if (existingYears.join(',') !== years.join(',')) {
    ctx.dom.listYearFilter.replaceChildren();
    const allOpt = document.createElement('option');
    allOpt.value = '';
    allOpt.textContent = t('Alle år', 'All years');
    ctx.dom.listYearFilter.append(allOpt);
    for (const year of years) {
      const opt = document.createElement('option');
      opt.value = year;
      opt.textContent = year;
      ctx.dom.listYearFilter.append(opt);
    }
  }
  if (ctx.state.listFilter.year !== '' && !years.includes(ctx.state.listFilter.year)) {
    ctx.state.listFilter = { ...ctx.state.listFilter, year: '' };
    persistListState(ctx);
  }
  ctx.dom.listYearFilter.value = ctx.state.listFilter.year;
  show(ctx.dom.listYearFilter, years.length > 1 || ctx.state.listFilter.year !== '');

  show(ctx.dom.listFilterReset, hasActiveFilters(ctx.state.listFilter));
}

export function scheduleServerListFilterIfNeeded(ctx: FakturaContext): void {
  if (ctx.state.serverSearchTimer !== null) {
    clearTimeout(ctx.state.serverSearchTimer);
    ctx.state.serverSearchTimer = null;
  }
  ctx.dom.listTableWrap.scrollTop = 0;
  if (ctx.state.documents.length < LIST_PAGE_LIMIT || !hasActiveFilters(ctx.state.listFilter)) {
    ctx.state.serverSearchDocs = null;
    render(ctx, ctx.state.documents);
    return;
  }
  render(ctx, ctx.state.documents);
  const seq = ++ctx.state.serverSearchSeq;
  ctx.state.serverSearchTimer = setTimeout(() => {
    void listFaktura(ctx.state.company.id, buildServerListQuery(ctx.state.listFilter, LIST_PAGE_LIMIT))
      .then((fetched) => {
        if (seq !== ctx.state.serverSearchSeq) return;
        ctx.state.serverSearchDocs = fetched;
        ctx.state.serverSearchHasMore = fetched.length >= LIST_PAGE_LIMIT;
        render(ctx, ctx.state.documents);
      })
      .catch(() => {
        // Keep the locally filtered slice if the network search fails.
      });
  }, 220);
}

/** ID på dokumentet som for øyeblikket er åpent i detalj- eller handlingskort under listen. */
export function activePanelInvoiceId(ctx: FakturaContext): number | null {
  return (
    ctx.state.viewing?.id ??
    ctx.state.paying?.id ??
    ctx.state.reminding?.id ??
    ctx.state.writingOff?.id ??
    ctx.state.crediting?.id ??
    ctx.state.redating?.id ??
    ctx.state.refunding?.id ??
    ctx.state.viewingAttachments?.id ??
    null
  );
}

/**
 * Hold valgt rad synlig inne i den kompakte tabellen uten å rulle hele siden.
 * Kjøres etter en kort animasjonsramme når høyden krymper slik at valgt rad
 * ikke forsvinner under kanten av rullefeltet.
 */
export function scrollRowIntoListView(ctx: FakturaContext, docId: number): void {
  const row = ctx.dom.listBody.querySelector<HTMLTableRowElement>(`tr[data-doc-id="${docId}"]`);
  if (row === null) return;
  const stickyHead = ctx.dom.listTableWrap.querySelector<HTMLElement>('thead');
  const headHeight = stickyHead?.getBoundingClientRect().height ?? 0;
  const wrapRect = ctx.dom.listTableWrap.getBoundingClientRect();
  const rowRect = row.getBoundingClientRect();
  const visibleTop = wrapRect.top + headHeight;
  if (rowRect.top < visibleTop) {
    ctx.dom.listTableWrap.scrollTop -= visibleTop - rowRect.top;
  } else if (rowRect.bottom > wrapRect.bottom) {
    ctx.dom.listTableWrap.scrollTop += rowRect.bottom - wrapRect.bottom;
  }
}

/**
 * Hold valgt rad synlig inne i den kompakte tabellen og sørg for at panelet
 * under ligger i synsfeltet etter at eventuelt høydeskifte er ferdig.
 */
export function focusActivePanel(ctx: FakturaContext, docId: number, panel: HTMLElement, wasCompact: boolean): void {
  const apply = (): void => {
    if (activePanelInvoiceId(ctx) !== docId || panel.hidden) return;
    scrollRowIntoListView(ctx, docId);
    revealPanelBelowList(panel);
  };
  if (wasCompact) {
    requestAnimationFrame(apply);
    return;
  }
  let done = false;
  const finish = (): void => {
    if (done) return;
    done = true;
    ctx.dom.listTableWrap.removeEventListener('transitionend', onEnd);
    apply();
  };
  const onEnd = (event: TransitionEvent): void => {
    if (event.target === ctx.dom.listTableWrap && event.propertyName === 'max-height') finish();
  };
  ctx.dom.listTableWrap.addEventListener('transitionend', onEnd);
  window.setTimeout(finish, 220);
}

/** Oppdater radmarkering, kompakt listehøyde og aria-tilstand uten å bygge om tabellen. */
export function syncOpenRowState(ctx: FakturaContext): void {
  const activeId = activePanelInvoiceId(ctx);
  const detailId = ctx.state.viewing?.id ?? null;
  if (activeId !== null) {
    ctx.dom.listTableWrap.dataset.compact = 'true';
  } else {
    delete ctx.dom.listTableWrap.dataset.compact;
  }
  for (const tr of ctx.dom.listBody.querySelectorAll<HTMLTableRowElement>('tr')) {
    const id = Number(tr.dataset.docId ?? '');
    const isSelected = activeId !== null && id === activeId;
    const isDetailOpen = detailId !== null && id === detailId;
    if (isSelected) {
      tr.dataset.open = 'true';
    } else {
      delete tr.dataset.open;
    }
    const numBtn = tr.querySelector<HTMLButtonElement>('button[data-detail-num]');
    if (numBtn !== null) {
      numBtn.setAttribute('aria-expanded', String(isDetailOpen));
      const item = ctx.state.documents.find((doc) => doc.id === id);
      if (item !== undefined) numBtn.setAttribute('aria-label', rowOpenAriaLabel(item, isDetailOpen));
    }
  }
}

export function render(ctx: FakturaContext, allDocs: Faktura[]): void {
  syncFilterControls(ctx, allDocs);
  syncSortHeaders(ctx);
  const activeFilter = hasActiveFilters(ctx.state.listFilter);
  const sourceDocs = activeFilter && ctx.state.serverSearchDocs !== null ? ctx.state.serverSearchDocs : allDocs;
  const visibleDocs = sortInvoices(filterInvoices(sourceDocs, ctx.state.listFilter), ctx.state.listSort);
  if (activeFilter && allDocs.length > 0) {
    ctx.dom.listFilterSummary.textContent = t(
      `Viser ${visibleDocs.length} av ${allDocs.length} dokumenter`,
      `Showing ${visibleDocs.length} of ${allDocs.length} documents`,
    );
    show(ctx.dom.listFilterSummary, true);
  } else {
    ctx.dom.listFilterSummary.textContent = '';
    show(ctx.dom.listFilterSummary, false);
  }

  const activeId = activePanelInvoiceId(ctx);
  const detailId = ctx.state.viewing?.id ?? null;
  if (activeId !== null) {
    ctx.dom.listTableWrap.dataset.compact = 'true';
  } else {
    delete ctx.dom.listTableWrap.dataset.compact;
  }

  ctx.dom.listBody.replaceChildren();
  for (const item of visibleDocs) {
    const row = document.createElement('tr');
    row.id = `utkast-${item.id}`;
    row.dataset.docId = String(item.id);
    if (item.payment_state === 'kreditert') row.dataset.credited = 'true';

    const openable = canOpenInvoiceDetail(item, ctx.state.mayWrite);
    const isSelected = activeId !== null && activeId === item.id;
    const isDetailOpen = openable && detailId === item.id;
    if (isSelected) row.dataset.open = 'true';
    if (openable) {
      row.dataset.clickable = 'true';
      row.addEventListener('click', (event) => {
        const target = event.target;
        if (
          target instanceof Element &&
          target.closest('a, button, input, select, textarea, label') !== null
        ) {
          return;
        }
        if ((window.getSelection()?.toString() ?? '').trim() !== '') return;
        if (ctx.state.viewing?.id === item.id) {
          ctx.actions.closeDetail();
        } else {
          ctx.actions.openDetail(item);
        }
      });
    }

    const numCell = document.createElement('td');
    numCell.className = 'col-num';
    if (openable) {
      const numBtn = document.createElement('button');
      numBtn.type = 'button';
      numBtn.className = 'invoice-open-btn';
      numBtn.dataset.detailNum = String(item.id);
      const numLabel = document.createElement('span');
      numLabel.className = 'invoice-open-num';
      numLabel.textContent = item.document_number ?? t('utkast', 'draft');
      numBtn.append(createRowChevron(), numLabel);
      numBtn.setAttribute('aria-expanded', String(isDetailOpen));
      numBtn.setAttribute('aria-controls', 'detail-card');
      numBtn.setAttribute('aria-label', rowOpenAriaLabel(item, isDetailOpen));
      numBtn.addEventListener('click', () => {
        if (ctx.state.viewing?.id === item.id) {
          ctx.actions.closeDetail();
        } else {
          ctx.actions.openDetail(item);
        }
      });
      numCell.append(numBtn);
    } else if (ctx.state.mayWrite && item.status === 'utkast') {
      const draftBtn = document.createElement('button');
      draftBtn.type = 'button';
      draftBtn.className = 'invoice-open-btn';
      draftBtn.textContent = t('utkast', 'draft');
      draftBtn.setAttribute('aria-label', t('Se over utkast', 'Review draft'));
      draftBtn.addEventListener('click', () => ctx.actions.openDraftReview(item));
      numCell.append(draftBtn);
    } else {
      numCell.textContent = item.document_number ?? t('utkast', 'draft');
    }

    const actionsCell = document.createElement('td');
    actionsCell.className = 'row-actions-cell';
    const actions = document.createElement('div');
    actions.className = 'row-actions';
    const shortcuts = listRowShortcuts(item, {
      mayWrite: ctx.state.mayWrite,
      mayWriteBooks: ctx.state.mayWriteBooks,
      canSendEhf: sendable(item, ctx.state.peppol),
    });
    for (const shortcut of shortcuts) {
      let control: HTMLButtonElement | HTMLAnchorElement;
      switch (shortcut.kind) {
        case 'edit':
          control = button(t('Endre', 'Edit'), () => ctx.actions.loadIntoForm(item));
          break;
        case 'pay':
          control = button(t('Registrer innbetaling', 'Record payment'), () => ctx.actions.openPayment(item));
          break;
        case 'reminder':
          control = button(t('Purring', 'Reminder'), () => void ctx.actions.openReminder(item));
          break;
        case 'send-ehf': {
          const label =
            item.ehf_sending === null ? localizedSendLabel() : localizedSendAgainLabel();
          const sendBtn = button(label, () => {
            if (sendBtn.disabled) return;
            sendBtn.disabled = true;
            void ctx.actions.sendEhf(item, ctx.dom.pageStatus).finally(() => {
              sendBtn.disabled = false;
            });
          });
          control = sendBtn;
          break;
        }
        case 'refund':
          control = button(t('Registrer utbetaling / refusjon', 'Record payout / refund'), () =>
            ctx.actions.openRefund(item),
          );
          break;
        case 'pdf':
          control = createDownloadButton('PDF', 'btn-link', (btn) =>
            downloadFakturaPdf(ctx.state.company.id, item, btn, ctx.dom.pageStatus),
          );
          break;
        case 'copy': {
          const copyBtn = button(
            t('Kopier', 'Copy'),
            () => void ctx.actions.copyFromDocument(item, copyBtn, ctx.dom.pageStatus),
          );
          control = copyBtn;
          break;
        }
        case 'delete': {
          const delBtn = button(t('Slett', 'Delete'), () => void ctx.actions.discard(item, delBtn));
          control = delBtn;
          break;
        }
      }
      control.dataset.actionTone = shortcut.tone;
      actions.append(control);
    }
    actionsCell.append(actions);

    const buyerCell = cell(item.buyer_name || '-', 'col-buyer');
    if (item.buyer_name) buyerCell.setAttribute('data-no-translate', '');

    row.append(
      numCell,
      cell(item.issue_date === null ? '-' : isoDate(item.issue_date), 'col-date'),
      buyerCell,
      cell(formatMoney(item.gross_total, item.currency_code), 'num'),
      statusCell(item),
      actionsCell,
    );
    ctx.dom.listBody.append(row);
  }
  const hasDocs = allDocs.length > 0;
  const moreAvailable =
    activeFilter && ctx.state.serverSearchDocs !== null ? ctx.state.serverSearchHasMore : ctx.state.listHasMore;
  const pager = el('#list-pager');
  show(pager, moreAvailable && visibleDocs.length > 0);
  if (moreAvailable && visibleDocs.length > 0) {
    el('#list-pager-info').textContent = t(
      `Viser ${visibleDocs.length} dokumenter. Flere kan lastes inn.`,
      `Showing ${visibleDocs.length} documents. More can be loaded.`,
    );
  }
  show(el('#list-toolbar'), hasDocs);
  show(el('#list-table-wrap'), visibleDocs.length > 0);
  show(el('#list-filter-empty'), hasDocs && visibleDocs.length === 0 && activeFilter);
  show(el('#list-empty'), !hasDocs);
}

// --- Actions -----------------------------------------------------------------------

export function syncListLoadingUI(ctx: FakturaContext): void {
  const loadingEl = document.querySelector<HTMLElement>('#faktura-list-loading');
  const showLoader = ctx.state.listLoading && !ctx.state.listLoaded;
  if (loadingEl !== null) show(loadingEl, showLoader);
  if (showLoader) {
    show(el('#list-toolbar'), false);
    show(el('#list-table-wrap'), false);
    show(el('#list-filter-empty'), false);
    show(el('#list-empty'), false);
    show(el('#list-pager'), false);
  }
}

const listRefreshSequences = new WeakMap<FakturaContext, RequestSequence>();

function listRefreshSequence(ctx: FakturaContext): RequestSequence {
  let seq = listRefreshSequences.get(ctx);
  if (seq === undefined) {
    seq = createRequestSequence();
    listRefreshSequences.set(ctx, seq);
  }
  return seq;
}

export async function refresh(ctx: FakturaContext): Promise<void> {
  const seq = listRefreshSequence(ctx);
  const ticket = seq.next();
  const companyId = ctx.state.company.id;
  ctx.state.listLoading = true;
  syncListLoadingUI(ctx);
  try {
    const docs = await listFaktura(companyId, { limit: LIST_PAGE_LIMIT, offset: 0 });
    if (!seq.isCurrent(ticket) || ctx.state.company.id !== companyId) return;
    const hasMore = docs.length >= LIST_PAGE_LIMIT;
    let searchDocs: Faktura[] | null = null;
    let searchHasMore = false;
    if (hasMore && hasActiveFilters(ctx.state.listFilter)) {
      const searchSeq = ++ctx.state.serverSearchSeq;
      const fetched = await listFaktura(
        companyId,
        buildServerListQuery(ctx.state.listFilter, LIST_PAGE_LIMIT),
      );
      if (!seq.isCurrent(ticket) || ctx.state.company.id !== companyId) return;
      if (searchSeq === ctx.state.serverSearchSeq) {
        searchDocs = fetched;
        searchHasMore = fetched.length >= LIST_PAGE_LIMIT;
      }
    }
    ctx.state.documents = docs;
    ctx.state.listHasMore = hasMore;
    ctx.state.serverSearchDocs = searchDocs;
    ctx.state.serverSearchHasMore = searchHasMore;
    if (ctx.state.viewing !== null) {
      const updated =
        ctx.state.documents.find((doc) => doc.id === ctx.state.viewing?.id) ??
        searchDocs?.find((doc) => doc.id === ctx.state.viewing?.id) ??
        null;
      if (updated !== null) {
        ctx.state.viewing = updated;
        ctx.actions.renderDetail(updated);
      } else {
        ctx.actions.closeDetail();
      }
    }
    ctx.state.listLoaded = true;
    ctx.state.listLoading = false;
    syncListLoadingUI(ctx);
    render(ctx, ctx.state.documents);
    ctx.actions.updateCopyPrevious();
  } catch (error: unknown) {
    if (seq.isCurrent(ticket)) {
      ctx.state.listLoading = false;
      syncListLoadingUI(ctx);
    }
    throw error;
  }
}

export function bindListEvents(ctx: FakturaContext): void {
  for (const pill of ctx.dom.listStatusPills) {
    pill.addEventListener('click', () => {
      const next = (pill.dataset.listStatus ?? 'alle') as FakturaStatusFilter;
      ctx.state.listFilter = applyStatusFilter(ctx.state.listFilter, next);
      persistListState(ctx);
      scheduleServerListFilterIfNeeded(ctx);
    });
  }

  ctx.dom.listSearchInput.addEventListener('input', () => {
    ctx.state.listFilter = { ...ctx.state.listFilter, search: ctx.dom.listSearchInput.value };
    scheduleServerListFilterIfNeeded(ctx);
  });

  ctx.dom.listTypeFilter.addEventListener('change', () => {
    ctx.state.listFilter = applyTypeFilter(ctx.state.listFilter, ctx.dom.listTypeFilter.value as FakturaTypeFilter);
    persistListState(ctx);
    scheduleServerListFilterIfNeeded(ctx);
  });

  ctx.dom.listHideCreditedInput.addEventListener('change', () => {
    ctx.state.listFilter = applyHideCredited(ctx.state.listFilter, ctx.dom.listHideCreditedInput.checked);
    persistListState(ctx);
    scheduleServerListFilterIfNeeded(ctx);
  });

  ctx.dom.listYearFilter.addEventListener('change', () => {
    ctx.state.listFilter = { ...ctx.state.listFilter, year: ctx.dom.listYearFilter.value };
    persistListState(ctx);
    scheduleServerListFilterIfNeeded(ctx);
  });

  ctx.dom.listFilterReset.addEventListener('click', () => resetListFilters(ctx));

  ctx.dom.listFilterEmptyReset.addEventListener('click', () => resetListFilters(ctx));

  for (const sortBtn of ctx.dom.listSortButtons) {
    sortBtn.addEventListener('click', () => {
      const col = sortBtn.dataset.sortCol as FakturaSortColumn | undefined;
      if (col === undefined) return;
      ctx.state.listSort = nextSortState(ctx.state.listSort, col);
      ctx.dom.listTableWrap.scrollTop = 0;
      persistListState(ctx);
      announceSort(ctx);
      render(ctx, ctx.state.documents);
    });
  }

  el('#list-more-btn').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#list-more-btn');
    if (btn.disabled) return;
    btn.disabled = true;
    const companyId = ctx.state.company.id;
    const activeFilter = hasActiveFilters(ctx.state.listFilter);
    const usingSearch = activeFilter && ctx.state.serverSearchDocs !== null;
    const searchSeqBefore = ctx.state.serverSearchSeq;
    const refreshSeq = listRefreshSequence(ctx);
    const refreshTicket = refreshSeq.next();
    const offset = usingSearch ? ctx.state.serverSearchDocs!.length : ctx.state.documents.length;
    const query = usingSearch
      ? { ...buildServerListQuery(ctx.state.listFilter, LIST_PAGE_LIMIT), offset }
      : { limit: LIST_PAGE_LIMIT, offset };
    void listFaktura(companyId, query)
      .then((moreDocs) => {
        if (ctx.state.company.id !== companyId || !refreshSeq.isCurrent(refreshTicket)) return;
        if (usingSearch) {
          if (searchSeqBefore !== ctx.state.serverSearchSeq) return;
          ctx.state.serverSearchDocs = [...(ctx.state.serverSearchDocs ?? []), ...moreDocs];
          ctx.state.serverSearchHasMore = moreDocs.length >= LIST_PAGE_LIMIT;
        } else {
          ctx.state.documents = [...ctx.state.documents, ...moreDocs];
          ctx.state.listHasMore = moreDocs.length >= LIST_PAGE_LIMIT;
        }
        render(ctx, ctx.state.documents);
      })
      .catch(() => {
        if (ctx.state.company.id !== companyId) return;
        setStatus(
          ctx.dom.pageStatus,
          t('Vi fikk ikke lastet flere fakturaer.', 'Could not load more invoices.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });
}
