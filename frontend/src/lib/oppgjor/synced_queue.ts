/**
 * Controller for the «Synkroniserte oppgjør» tab on `/oppgjor/`.
 *
 * Lists canonical commerce events fetched via live APIs or signed webhooks,
 * previews exact balanced double-entry lines with Rule-12 VAT override controls,
 * and supports 1-click booking, bulk booking, ignoring, and restoring.
 */

import { parseOreBigInt } from '../amount';
import {
  ApiError,
  bookAllReadyCommerceEvents,
  bookCommerceEvent,
  type CanonicalBookingPreview,
  type CommerceConnection,
  type CommerceEventSummary,
  type Company,
  type EventBookingOverridesPayload,
  ignoreCommerceEvent,
  listCommerceConnections,
  listCommerceEvents,
  previewCommerceEvent,
  restoreCommerceEvent,
  syncCommerceConnection,
} from '../api';
import {
  createRequestSequence,
  refreshAfterWrite,
  refreshFailedNotice,
  refreshSafely,
} from '../async_guards';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDateDotted as formatDateNb, kroner as kr } from '../format';
import { t } from '../i18n';
import { COMMERCE_TAX_CODE_OPTIONS, createCategoryIcon, eventStatusBadge } from '../koblinger';
import { bilagUrl, isVatActiveOn } from '../oppgjor';

export interface SyncedQueueDeps {
  getCompany: () => Company;
  mayWrite: () => boolean;
}

export function createSyncedOppgjorQueue(deps: SyncedQueueDeps) {
  const statusEl = el<HTMLParagraphElement>('#synced-status');
  const readonlyHint = el<HTMLParagraphElement>('#synced-readonly-hint');
  const receiptEl = el<HTMLDivElement>('#synced-receipt');
  const receiptTitle = el<HTMLParagraphElement>('#synced-receipt-title');
  const receiptMeta = el<HTMLParagraphElement>('#synced-receipt-meta');
  const receiptLink = el<HTMLAnchorElement>('#synced-receipt-link');
  const receiptClose = el<HTMLButtonElement>('#synced-receipt-close');
  const statusFilterSelect = el<HTMLSelectElement>('#synced-status-filter');
  const connFilterSelect = el<HTMLSelectElement>('#synced-connection-filter');
  const btnSyncNow = el<HTMLButtonElement>('#btn-sync-now');
  const btnBookAll = el<HTMLButtonElement>('#btn-book-all-synced');
  const noConnBox = el<HTMLDivElement>('#synced-no-connections');
  const emptyBox = el<HTMLDivElement>('#synced-empty');
  const emptyText = el<HTMLParagraphElement>('#synced-empty-text');
  const eventsList = el<HTMLUListElement>('#synced-events-list');
  const tabCountBadge = el<HTMLSpanElement>('#tab-synkronisert-count');

  let connections: CommerceConnection[] = [];
  let events: CommerceEventSummary[] = [];
  let openEventId: number | null = null;
  let openRowRef: { id: number; summary: HTMLDivElement; drawer: HTMLDivElement } | null = null;
  const overridesByEvent = new Map<number, EventBookingOverridesPayload>();
  const mutatingEventIds = new Set<number>();
  let isSyncingAll = false;
  let isBookingAll = false;

  function errMsg(error: unknown, fallback: string): string {
    return error instanceof ApiError ? error.message : fallback;
  }

  function showReceipt(title: string, meta: string, voucherNo?: string): void {
    receiptTitle.textContent = title;
    receiptMeta.textContent = meta;
    receiptLink.href = voucherNo ? bilagUrl(voucherNo) : '/bilag/';
    show(receiptEl, true);
  }

  function populateConnectionFilter(): void {
    const prev = connFilterSelect.value;
    connFilterSelect.replaceChildren();
    const allOpt = document.createElement('option');
    allOpt.value = '';
    allOpt.textContent = t('Alle tilkoblinger', 'All connections');
    connFilterSelect.append(allOpt);
    for (const conn of connections) {
      const opt = document.createElement('option');
      opt.value = String(conn.id);
      opt.textContent = `${conn.display_name} (${conn.provider_name})`;
      connFilterSelect.append(opt);
    }
    if (prev && connections.some((c) => String(c.id) === prev)) {
      connFilterSelect.value = prev;
    }
  }

  function updateToolbarVisibility(counts: Record<string, number>): void {
    const openCount = (counts.pending ?? 0) + (counts.needs_review ?? 0) + (counts.error ?? 0);
    const readyCount = counts.pending ?? 0;
    show(tabCountBadge, openCount > 0);
    tabCountBadge.textContent = String(openCount);

    const hasPollable = connections.some((c) => c.supports_polling && c.status !== 'paused');
    const canWrite = deps.mayWrite();
    show(readonlyHint, !canWrite);
    show(btnSyncNow, canWrite && hasPollable);
    show(btnBookAll, canWrite && readyCount > 0);
    btnBookAll.textContent = t(
      `Bokfør alle klare (${readyCount})`,
      `Book all ready (${readyCount})`,
    );
  }

  const drawerSeqByEvent = new Map<number, number>();

  async function renderDrawerContent(
    drawer: HTMLDivElement,
    ev: CommerceEventSummary,
  ): Promise<void> {
    const seq = (drawerSeqByEvent.get(ev.id) ?? 0) + 1;
    drawerSeqByEvent.set(ev.id, seq);
    const isStale = (): boolean => drawerSeqByEvent.get(ev.id) !== seq || !drawer.isConnected;
    const company = deps.getCompany();
    const canWrite = deps.mayWrite();
    drawer.replaceChildren();

    const loadingNote = document.createElement('p');
    loadingNote.className = 'card-hint';
    loadingNote.textContent = t('Beregner kontering …', 'Calculating voucher preview …');
    drawer.append(loadingNote);

    try {
      const currentOverrides = overridesByEvent.get(ev.id) ?? {};
      const preview: CanonicalBookingPreview = await previewCommerceEvent(
        company.id,
        ev.id,
        currentOverrides,
      );
      if (isStale()) return;
      drawer.replaceChildren();

      // KPIs
      const kpis = document.createElement('div');
      kpis.className = 'oppgjor-sync-kpis';
      const kpiItems: Array<[string, string]> = [
        [t('Bruttosalg', 'Gross sales'), kr(preview.gross_sales)],
        [t('Refusjoner', 'Refunds'), kr(preview.refunds)],
        [t('Gebyrer (mva-fritt)', 'Fees (VAT-exempt)'), kr(preview.fees)],
        [t('Netto oppgjør', 'Net settlement'), kr(preview.net_amount)],
      ];
      for (const [label, val] of kpiItems) {
        const box = document.createElement('div');
        box.className = 'oppgjor-sync-kpi';
        const lbl = document.createElement('span');
        lbl.className = 'oppgjor-sync-kpi-label';
        lbl.textContent = label;
        const v = document.createElement('span');
        v.className = 'oppgjor-sync-kpi-val';
        v.textContent = val;
        box.append(lbl, v);
        kpis.append(box);
      }
      drawer.append(kpis);

      // Warnings / blocking reasons
      const allMsgs = Array.from(new Set([...preview.blocking_reasons, ...preview.warnings]));
      if (allMsgs.length > 0) {
        const warnBox = document.createElement('div');
        warnBox.className = 'oppgjor-sync-warnings';
        const strong = document.createElement('strong');
        strong.textContent =
          preview.blocking_reasons.length > 0
            ? t('Krever bekreftelse før bokføring', 'Needs confirmation before booking')
            : t('Merknader', 'Notes');
        const ul = document.createElement('ul');
        for (const msg of allMsgs) {
          const li = document.createElement('li');
          li.textContent = msg;
          ul.append(li);
        }
        warnBox.append(strong, ul);
        drawer.append(warnBox);
      }

      const drawerControls: Array<HTMLButtonElement | HTMLSelectElement> = [];
      const setDrawerBusy = (busy: boolean) => {
        for (const ctrl of drawerControls) {
          ctrl.disabled = busy || !canWrite;
        }
      };

      // Inline VAT & payout account controls (unbooked events)
      if (ev.status !== 'booked' && preview.sale_lines.length > 0) {
        const overBox = document.createElement('div');
        overBox.className = 'oppgjor-sync-overrides';
        const vatActive = isVatActiveOn(company, ev.event_date);

        for (const sl of preview.sale_lines) {
          if (sl.category === 'gift_card') continue;
          const field = document.createElement('label');
          field.className = 'field';
          const lbl = document.createElement('span');
          lbl.textContent = `${sl.description || t('Salgslinje', 'Sales line')} (${kr(sl.gross_amount)})`;
          const sel = document.createElement('select');
          const selectedValue =
            currentOverrides.tax_code_overrides?.[sl.index] ?? sl.resolved_tax_code ?? '';
          for (const opt of COMMERCE_TAX_CODE_OPTIONS) {
            if (!opt.value) {
              const emptyOpt = document.createElement('option');
              emptyOpt.value = '';
              emptyOpt.textContent = t('Velg mva-kode …', 'Select VAT code …');
              sel.append(emptyOpt);
              continue;
            }
            const o = document.createElement('option');
            o.value = opt.value;
            o.textContent = t(opt.labelNb, opt.labelEn);
            // Hide VAT codes that do not fit the company's VAT status on event_date
            // (never remove, so an existing selected code still renders).
            const allowed = vatActive ? opt.value !== '0' : opt.value === '0';
            if (!allowed && opt.value !== selectedValue) {
              o.hidden = true;
            }
            sel.append(o);
          }
          sel.value = selectedValue;
          sel.disabled = !canWrite || mutatingEventIds.has(ev.id);
          drawerControls.push(sel);
          sel.addEventListener('change', () => {
            if (mutatingEventIds.has(ev.id)) return;
            const latest = overridesByEvent.get(ev.id) ?? {};
            const next: EventBookingOverridesPayload = {
              ...latest,
              tax_code_overrides: {
                ...(latest.tax_code_overrides ?? {}),
                ...(sel.value ? { [sl.index]: sel.value } : {}),
              },
            };
            if (!sel.value && next.tax_code_overrides) {
              delete next.tax_code_overrides[sl.index];
            }
            overridesByEvent.set(ev.id, next);
            void renderDrawerContent(drawer, ev);
          });
          field.append(lbl, sel);
          if (sl.needs_review && sl.review_reason) {
            const hint = document.createElement('span');
            hint.className = 'field-hint';
            hint.textContent = sl.review_reason;
            field.append(hint);
          }
          overBox.append(field);
        }

        // Payout account toggle (1580 vs 1920)
        const payField = document.createElement('label');
        payField.className = 'field';
        const payLbl = document.createElement('span');
        payLbl.textContent = t('Motkonto for oppgjør', 'Settlement account');
        const paySel = document.createElement('select');
        const optDefault = document.createElement('option');
        optDefault.value = '';
        optDefault.textContent = t('Bruk tilkoblingens standard', 'Use connection default');
        const optClearing = document.createElement('option');
        optClearing.value = '1580';
        optClearing.textContent = t('1580 Oppgjørskonto (fordring)', '1580 Clearing receivable');
        const optBank = document.createElement('option');
        optBank.value = '1920';
        optBank.textContent = t('1920 Bankinnskudd', '1920 Bank account');
        paySel.append(optDefault, optClearing, optBank);
        paySel.value = currentOverrides.payout_account ?? '';
        paySel.disabled = !canWrite || mutatingEventIds.has(ev.id);
        drawerControls.push(paySel);
        paySel.addEventListener('change', () => {
          if (mutatingEventIds.has(ev.id)) return;
          const latest = overridesByEvent.get(ev.id) ?? {};
          const next: EventBookingOverridesPayload = {
            ...latest,
            payout_account: paySel.value || null,
            use_clearing_account: paySel.value === '1580' ? true : paySel.value === '1920' ? false : null,
          };
          overridesByEvent.set(ev.id, next);
          void renderDrawerContent(drawer, ev);
        });
        payField.append(payLbl, paySel);
        overBox.append(payField);

        drawer.append(overBox);
      }

      // Double-entry preview table
      if (preview.lines.length > 0) {
        const tblWrap = document.createElement('div');
        tblWrap.className = 'oppgjor-sync-table-wrap';
        const table = document.createElement('table');
        table.className = 'oppgjor-sync-table';
        const thead = document.createElement('thead');
        const headRow = document.createElement('tr');
        for (const [label, isNum] of [
          [t('Konto', 'Account'), false],
          [t('Tekst', 'Description'), false],
          [t('MVA', 'VAT'), false],
          [t('Debet', 'Debit'), true],
          [t('Kredit', 'Credit'), true],
        ] as const) {
          const th = document.createElement('th');
          th.scope = 'col';
          if (isNum) th.className = 'num';
          th.textContent = label;
          headRow.append(th);
        }
        thead.append(headRow);
        const tbody = document.createElement('tbody');
        for (const ln of preview.lines) {
          const tr = document.createElement('tr');
          const tdAcc = document.createElement('td');
          tdAcc.textContent = `${ln.account_number} ${ln.account_description}`;
          const tdDesc = document.createElement('td');
          tdDesc.textContent = ln.description;
          const tdVat = document.createElement('td');
          tdVat.textContent = ln.tax_code ?? '–';
          const tdDeb = document.createElement('td');
          tdDeb.className = 'num';
          tdDeb.textContent = parseOreBigInt(ln.debit) > 0n ? kr(ln.debit) : '–';
          const tdCred = document.createElement('td');
          tdCred.className = 'num';
          tdCred.textContent = parseOreBigInt(ln.credit) > 0n ? kr(ln.credit) : '–';
          tr.append(tdAcc, tdDesc, tdVat, tdDeb, tdCred);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        tblWrap.append(table);
        drawer.append(tblWrap);
      }

      // Action bar
      const bar = document.createElement('div');
      bar.className = 'oppgjor-sync-drawer-actions';
      const leftBtns = document.createElement('div');
      leftBtns.className = 'oppgjor-sync-actions';

      if (ev.status === 'booked' && ev.booked_voucher_no) {
        const link = document.createElement('a');
        link.className = 'btn btn-ghost btn-small';
        link.href = bilagUrl(ev.booked_voucher_no);
        link.textContent = t(
          `Åpne bilag ${ev.booked_voucher_no} →`,
          `Open voucher ${ev.booked_voucher_no} →`,
        );
        leftBtns.append(link);
      } else if (ev.status === 'ignored' && canWrite) {
        const restoreBtn = document.createElement('button');
        restoreBtn.type = 'button';
        restoreBtn.className = 'btn btn-ghost btn-small';
        restoreBtn.textContent = t('Gjenopprett til kø', 'Restore to queue');
        drawerControls.push(restoreBtn);
        restoreBtn.addEventListener('click', async () => {
          if (!deps.mayWrite() || mutatingEventIds.has(ev.id) || isBookingAll || isSyncingAll) return;
          mutatingEventIds.add(ev.id);
          setDrawerBusy(true);
          try {
            await restoreCommerceEvent(company.id, ev.id);
            ev.status = 'pending';
            openEventId = null;
            if (openRowRef?.id === ev.id) {
              openRowRef.summary.setAttribute('aria-expanded', 'false');
              openRowRef = null;
            }
            drawer.hidden = true;
            await refreshAfterWrite(
              () => refresh(true),
              statusEl,
              t('Oppgjøret er gjenopprettet til køen.', 'Settlement restored to the queue.'),
            );
          } catch (error: unknown) {
            setDrawerBusy(false);
            setStatus(statusEl, errMsg(error, t('Kunne ikke gjenopprette.', 'Could not restore.')), 'error');
          } finally {
            mutatingEventIds.delete(ev.id);
          }
        });
        leftBtns.append(restoreBtn);
      } else if (canWrite) {
        const bookBtn = document.createElement('button');
        bookBtn.type = 'button';
        bookBtn.className = 'btn btn-primary btn-small';
        bookBtn.disabled = !preview.can_book || mutatingEventIds.has(ev.id);
        bookBtn.textContent = t('Bokfør bilag', 'Book voucher');

        const ignoreBtn = document.createElement('button');
        ignoreBtn.type = 'button';
        ignoreBtn.className = 'btn btn-ghost btn-small';
        ignoreBtn.disabled = mutatingEventIds.has(ev.id);
        ignoreBtn.textContent = t('Ignorer', 'Ignore');

        drawerControls.push(bookBtn, ignoreBtn);

        bookBtn.addEventListener('click', async () => {
          if (
            !deps.mayWrite() ||
            !preview.can_book ||
            mutatingEventIds.has(ev.id) ||
            isBookingAll ||
            isSyncingAll
          ) {
            return;
          }
          clearStatus(statusEl);
          mutatingEventIds.add(ev.id);
          setDrawerBusy(true);
          bookBtn.textContent = t('Bokfører …', 'Booking …');
          try {
            const booked = await bookCommerceEvent(
              company.id,
              ev.id,
              overridesByEvent.get(ev.id),
            );
            ev.status = 'booked';
            ev.booked_voucher_no = booked.voucher_no;
            openEventId = null;
            if (openRowRef?.id === ev.id) {
              openRowRef.summary.setAttribute('aria-expanded', 'false');
              openRowRef = null;
            }
            drawer.hidden = true;
            overridesByEvent.delete(ev.id);
            showReceipt(
              t(`Bilag ${booked.voucher_no} er bokført`, `Voucher ${booked.voucher_no} booked`),
              `${booked.description} · ${kr(booked.total_debit)}`,
              booked.voucher_no,
            );
            await refreshAfterWrite(
              () => refresh(true),
              statusEl,
              t(`Bilag ${booked.voucher_no} er bokført.`, `Voucher ${booked.voucher_no} booked.`),
            );
          } catch (error: unknown) {
            setDrawerBusy(false);
            bookBtn.disabled = !preview.can_book;
            bookBtn.textContent = t('Bokfør bilag', 'Book voucher');
            setStatus(
              statusEl,
              errMsg(error, t('Kunne ikke bokføre oppgjøret.', 'Could not book settlement.')),
              'error',
            );
          } finally {
            mutatingEventIds.delete(ev.id);
          }
        });

        ignoreBtn.addEventListener('click', async () => {
          if (!deps.mayWrite() || mutatingEventIds.has(ev.id) || isBookingAll || isSyncingAll) return;
          mutatingEventIds.add(ev.id);
          setDrawerBusy(true);
          try {
            await ignoreCommerceEvent(company.id, ev.id);
            ev.status = 'ignored';
            openEventId = null;
            if (openRowRef?.id === ev.id) {
              openRowRef.summary.setAttribute('aria-expanded', 'false');
              openRowRef = null;
            }
            drawer.hidden = true;
            await refreshAfterWrite(
              () => refresh(true),
              statusEl,
              t('Oppgjøret er ignorert.', 'Settlement ignored.'),
            );
          } catch (error: unknown) {
            setDrawerBusy(false);
            bookBtn.disabled = !preview.can_book;
            setStatus(statusEl, errMsg(error, t('Kunne ikke ignorere.', 'Could not ignore.')), 'error');
          } finally {
            mutatingEventIds.delete(ev.id);
          }
        });
        leftBtns.append(bookBtn, ignoreBtn);
      }

      const totalsNote = document.createElement('span');
      totalsNote.className = 'oppgjor-sync-meta';
      totalsNote.textContent = `${t('Sum debet/kredit:', 'Total debit/credit:')} ${kr(preview.total_debit)}`;

      bar.append(leftBtns, totalsNote);
      drawer.append(bar);
    } catch (error: unknown) {
      if (isStale()) return;
      drawer.replaceChildren();
      const errP = document.createElement('p');
      errP.className = 'status';
      errP.dataset.tone = 'error';
      errP.textContent = errMsg(
        error,
        t('Kunne ikke forhåndsvise konteringen.', 'Could not preview voucher lines.'),
      );
      drawer.append(errP);
    }
  }

  function renderEvents(): void {
    eventsList.replaceChildren();
    openRowRef = null;
    const hasConns = connections.length > 0;
    show(noConnBox, !hasConns && events.length === 0);
    show(emptyBox, hasConns && events.length === 0);
    show(eventsList, events.length > 0);
    if (hasConns && events.length === 0) {
      emptyText.textContent =
        statusFilterSelect.value === 'open'
          ? t(
              'Alt er bokført. Trykk «Synkroniser nå» for å hente nye oppgjør fra tilkoblede tjenester.',
              'Everything is booked. Click "Sync now" to fetch new settlements from connected services.',
            )
          : t('Ingen oppgjør passer valgt filter.', 'No settlements match the selected filter.');
      return;
    }

    const connById = new Map(connections.map((c) => [c.id, c]));

    for (const ev of events) {
      const li = document.createElement('li');
      li.className = 'oppgjor-sync-item';

      const summary = document.createElement('div');
      summary.className = 'oppgjor-sync-summary';
      summary.setAttribute('role', 'button');
      summary.tabIndex = 0;
      const isOpen = openEventId === ev.id;
      summary.setAttribute('aria-expanded', String(isOpen));

      const main = document.createElement('div');
      main.className = 'oppgjor-sync-main';

      const conn = connById.get(ev.connection_id);
      const cat = conn?.category ?? (ev.event_kind === 'daily_sales' ? 'kassasystem' : 'betaling');
      const mono = document.createElement('span');
      mono.className = 'oppgjor-sync-badge-mono';
      mono.dataset.cat = cat;
      mono.setAttribute('aria-hidden', 'true');
      mono.append(createCategoryIcon(cat));

      const textBox = document.createElement('div');
      textBox.className = 'oppgjor-sync-text';
      const title = document.createElement('span');
      title.className = 'oppgjor-sync-title';
      title.textContent = ev.description || `${ev.provider_name} ${ev.reference}`;
      const meta = document.createElement('span');
      meta.className = 'oppgjor-sync-meta';
      const kindLbl =
        ev.event_kind === 'daily_sales'
          ? t('Dagssalg / Z-rapport', 'Daily sales / Z-report')
          : t('Betalingsoppgjør', 'Payment settlement');
      meta.textContent = `${formatDateNb(ev.event_date)} · ${ev.provider_name} · ${kindLbl}`;
      textBox.append(title, meta);
      main.append(mono, textBox);

      const figs = document.createElement('div');
      figs.className = 'oppgjor-sync-figures';

      const amtSpan = document.createElement('span');
      amtSpan.className = 'oppgjor-sync-amount';
      const evCcy = (ev.currency || 'NOK').trim().toUpperCase();
      amtSpan.textContent = evCcy === 'NOK' ? kr(ev.net_amount) : `${ev.net_amount} ${evCcy}`;

      const badge = eventStatusBadge(ev);
      const pill = document.createElement('span');
      pill.className = 'oppgjor-sync-pill';
      pill.dataset.tone = badge.tone;
      pill.textContent = badge.label;

      figs.append(amtSpan, pill);
      summary.append(main, figs);

      const drawer = document.createElement('div');
      drawer.className = 'oppgjor-sync-drawer';
      drawer.id = `synced-drawer-${ev.id}`;
      drawer.hidden = !isOpen;
      summary.setAttribute('aria-controls', drawer.id);

      const toggleDrawer = (): void => {
        if (openEventId === ev.id) {
          openEventId = null;
          drawerSeqByEvent.set(ev.id, (drawerSeqByEvent.get(ev.id) ?? 0) + 1);
          drawer.hidden = true;
          summary.setAttribute('aria-expanded', 'false');
          if (openRowRef?.id === ev.id) openRowRef = null;
        } else {
          if (openRowRef !== null && openRowRef.id !== ev.id) {
            drawerSeqByEvent.set(openRowRef.id, (drawerSeqByEvent.get(openRowRef.id) ?? 0) + 1);
            openRowRef.drawer.hidden = true;
            openRowRef.summary.setAttribute('aria-expanded', 'false');
          }
          openEventId = ev.id;
          drawer.hidden = false;
          summary.setAttribute('aria-expanded', 'true');
          openRowRef = { id: ev.id, summary, drawer };
          void renderDrawerContent(drawer, ev);
        }
      };

      summary.addEventListener('click', toggleDrawer);
      summary.addEventListener('keydown', (keyEv) => {
        if (keyEv.key === 'Enter' || keyEv.key === ' ') {
          keyEv.preventDefault();
          toggleDrawer();
        }
      });

      li.append(summary, drawer);
      eventsList.append(li);

      if (isOpen) {
        openRowRef = { id: ev.id, summary, drawer };
        void renderDrawerContent(drawer, ev);
      }
    }
  }

  const refreshSeq = createRequestSequence();

  function selectedConnectionId(): number | undefined {
    const raw = connFilterSelect.value.trim();
    if (!/^\d+$/.test(raw)) return undefined;
    const parsed = Number(raw);
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : undefined;
  }

  async function refresh(throwOnError = false): Promise<number> {
    const company = deps.getCompany();
    const ticket = refreshSeq.next();
    if (!throwOnError) clearStatus(statusEl);
    const connIdVal = selectedConnectionId();
    try {
      const [connRes, evRes] = await Promise.all([
        listCommerceConnections(company.id),
        listCommerceEvents(company.id, {
          status: statusFilterSelect.value || 'open',
          connection_id: connIdVal,
        }),
      ]);
      if (!refreshSeq.isCurrent(ticket)) return 0;
      connections = connRes.connections;
      events = evRes.events;
      populateConnectionFilter();
      updateToolbarVisibility(evRes.counts);
      renderEvents();
      return (
        (evRes.counts.pending ?? 0) + (evRes.counts.needs_review ?? 0) + (evRes.counts.error ?? 0)
      );
    } catch (error: unknown) {
      if (!refreshSeq.isCurrent(ticket)) return 0;
      if (throwOnError) throw error;
      setStatus(
        statusEl,
        errMsg(error, t('Kunne ikke hente synkroniserte oppgjør.', 'Could not load synced settlements.')),
        'error',
      );
      return 0;
    }
  }

  async function handleSyncAll(): Promise<void> {
    if (!deps.mayWrite() || isSyncingAll || isBookingAll) return;
    const company = deps.getCompany();
    const selectedId = selectedConnectionId() ?? null;
    const targets = connections.filter(
      (c) =>
        c.supports_polling &&
        c.status !== 'paused' &&
        (selectedId === null || c.id === selectedId),
    );
    if (targets.length === 0) return;
    clearStatus(statusEl);
    isSyncingAll = true;
    btnSyncNow.disabled = true;
    btnBookAll.disabled = true;
    const prevText = btnSyncNow.textContent ?? '';
    btnSyncNow.textContent = t('Synkroniserer …', 'Syncing …');
    let created = 0;
    let autoBooked = 0;
    const errs: string[] = [];
    try {
      for (const conn of targets) {
        try {
          const res = await syncCommerceConnection(company.id, conn.id);
          created += res.created_count;
          autoBooked += res.auto_booked_count;
        } catch (error: unknown) {
          errs.push(`${conn.display_name}: ${errMsg(error, t('feilet', 'failed'))}`);
        }
      }
      const fetchedPart =
        created > 0
          ? t(
              `Hentet ${created} nye oppgjør${autoBooked > 0 ? ` (${autoBooked} bokført automatisk)` : ''}.`,
              `Fetched ${created} new settlements${autoBooked > 0 ? ` (${autoBooked} auto-booked)` : ''}.`,
            )
          : '';
      const summary =
        errs.length > 0
          ? fetchedPart
            ? `${fetchedPart} ${errs.join(' · ')}`
            : errs.join(' · ')
          : fetchedPart || t('Ingen nye oppgjør funnet.', 'No new settlements found.');
      const tone: 'ok' | 'error' = errs.length > 0 ? 'error' : 'ok';
      setStatus(statusEl, summary, tone);
      await refreshSafely(
        () => refresh(true),
        () => setStatus(statusEl, refreshFailedNotice(summary), tone),
      );
    } finally {
      isSyncingAll = false;
      btnSyncNow.disabled = false;
      btnBookAll.disabled = false;
      btnSyncNow.textContent = prevText;
    }
  }

  async function handleBookAll(): Promise<void> {
    if (!deps.mayWrite() || isBookingAll || isSyncingAll || mutatingEventIds.size > 0) return;
    const company = deps.getCompany();
    const selectedId = selectedConnectionId();
    clearStatus(statusEl);
    isBookingAll = true;
    btnBookAll.disabled = true;
    btnSyncNow.disabled = true;
    try {
      const outcome = await bookAllReadyCommerceEvents(company.id, selectedId);
      if (outcome.booked_count > 0) {
        openEventId = null;
        showReceipt(
          t(
            `Bokførte ${outcome.booked_count} oppgjør`,
            `Booked ${outcome.booked_count} settlements`,
          ),
          outcome.skipped_count > 0
            ? t(
                `Bilag: ${outcome.booked_voucher_nos.join(', ')} (${outcome.skipped_count} hoppet over for gjennomsyn).`,
                `Vouchers: ${outcome.booked_voucher_nos.join(', ')} (${outcome.skipped_count} skipped for review).`,
              )
            : `${t('Bilag:', 'Vouchers:')} ${outcome.booked_voucher_nos.join(', ')}`,
        );
        await refreshSafely(
          () => refresh(true),
          () => setStatus(statusEl, refreshFailedNotice(), 'ok'),
        );
      } else {
        const noBookMsg = t(
          'Ingen klare oppgjør kunne bokføres automatisk (kontroller eventuelle varsler).',
          'No ready settlements could be booked automatically (check any warnings).',
        );
        setStatus(statusEl, noBookMsg, 'error');
        await refreshSafely(
          () => refresh(true),
          () => setStatus(statusEl, refreshFailedNotice(noBookMsg), 'error'),
        );
      }
    } catch (error: unknown) {
      setStatus(
        statusEl,
        errMsg(error, t('Kunne ikke bokføre alle oppgjør.', 'Could not bulk-book settlements.')),
        'error',
      );
    } finally {
      isBookingAll = false;
      btnBookAll.disabled = false;
      btnSyncNow.disabled = false;
    }
  }

  function wire(): void {
    const params = new URLSearchParams(window.location.search);
    const initialConn = (params.get('kobling') ?? '').trim();
    if (/^\d+$/.test(initialConn) && Number(initialConn) > 0) {
      const opt = document.createElement('option');
      opt.value = initialConn;
      opt.textContent = initialConn;
      connFilterSelect.append(opt);
      connFilterSelect.value = initialConn;
    }

    statusFilterSelect.addEventListener('change', () => {
      openEventId = null;
      void refresh();
    });
    connFilterSelect.addEventListener('change', () => {
      openEventId = null;
      void refresh();
    });
    btnSyncNow.addEventListener('click', () => void handleSyncAll());
    btnBookAll.addEventListener('click', () => void handleBookAll());
    receiptClose.addEventListener('click', () => show(receiptEl, false));
  }

  return { wire, refresh };
}
