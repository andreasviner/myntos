/**
 * Controller for the «Synkroniserte oppgjør» tab on `/oppgjor/`.
 *
 * Lists canonical commerce events fetched via live APIs or signed webhooks,
 * previews exact balanced double-entry lines with Rule-12 VAT override controls,
 * and supports 1-click booking, bulk booking, ignoring, and restoring.
 */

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
import { clearStatus, el, setStatus, show } from '../dom';
import { kroner as kr } from '../format';
import { t } from '../i18n';
import { COMMERCE_TAX_CODE_OPTIONS, createCategoryIcon, eventStatusBadge } from '../koblinger';
import { bilagUrl } from '../oppgjor';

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
  const overridesByEvent = new Map<number, EventBookingOverridesPayload>();

  function errMsg(error: unknown, fallback: string): string {
    return error instanceof ApiError ? error.message : fallback;
  }

  function formatDateNb(iso: string): string {
    const parts = iso.split('-');
    if (parts.length !== 3) return iso;
    return `${parts[2]}.${parts[1]}.${parts[0]}`;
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

  async function renderDrawerContent(
    drawer: HTMLDivElement,
    ev: CommerceEventSummary,
  ): Promise<void> {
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

      // Inline VAT & payout account controls (unbooked events)
      if (ev.status !== 'booked' && preview.sale_lines.length > 0) {
        const overBox = document.createElement('div');
        overBox.className = 'oppgjor-sync-overrides';

        for (const sl of preview.sale_lines) {
          if (sl.category === 'gift_card') continue;
          const field = document.createElement('label');
          field.className = 'field';
          const lbl = document.createElement('span');
          lbl.textContent = `${sl.description || t('Salgslinje', 'Sales line')} (${kr(sl.gross_amount)})`;
          const sel = document.createElement('select');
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
            sel.append(o);
          }
          sel.value =
            currentOverrides.tax_code_overrides?.[sl.index] ?? sl.resolved_tax_code ?? '';
          sel.disabled = !canWrite;
          sel.addEventListener('change', () => {
            const next: EventBookingOverridesPayload = {
              ...currentOverrides,
              tax_code_overrides: {
                ...(currentOverrides.tax_code_overrides ?? {}),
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
        paySel.disabled = !canWrite;
        paySel.addEventListener('change', () => {
          const next: EventBookingOverridesPayload = {
            ...currentOverrides,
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
          tdDeb.textContent = Number(ln.debit) > 0 ? kr(ln.debit) : '–';
          const tdCred = document.createElement('td');
          tdCred.className = 'num';
          tdCred.textContent = Number(ln.credit) > 0 ? kr(ln.credit) : '–';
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
        restoreBtn.addEventListener('click', async () => {
          restoreBtn.disabled = true;
          try {
            await restoreCommerceEvent(company.id, ev.id);
            await refresh();
          } catch (error: unknown) {
            setStatus(statusEl, errMsg(error, t('Kunne ikke gjenopprette.', 'Could not restore.')), 'error');
          }
        });
        leftBtns.append(restoreBtn);
      } else if (canWrite) {
        const bookBtn = document.createElement('button');
        bookBtn.type = 'button';
        bookBtn.className = 'btn btn-primary btn-small';
        bookBtn.disabled = !preview.can_book;
        bookBtn.textContent = t('Bokfør bilag', 'Book voucher');
        bookBtn.addEventListener('click', async () => {
          clearStatus(statusEl);
          bookBtn.disabled = true;
          try {
            const booked = await bookCommerceEvent(
              company.id,
              ev.id,
              overridesByEvent.get(ev.id),
            );
            openEventId = null;
            overridesByEvent.delete(ev.id);
            showReceipt(
              t(`Bilag ${booked.voucher_no} er bokført`, `Voucher ${booked.voucher_no} booked`),
              `${booked.description} · ${kr(booked.total_debit)}`,
              booked.voucher_no,
            );
            await refresh();
          } catch (error: unknown) {
            bookBtn.disabled = false;
            setStatus(
              statusEl,
              errMsg(error, t('Kunne ikke bokføre oppgjøret.', 'Could not book settlement.')),
              'error',
            );
          }
        });

        const ignoreBtn = document.createElement('button');
        ignoreBtn.type = 'button';
        ignoreBtn.className = 'btn btn-ghost btn-small';
        ignoreBtn.textContent = t('Ignorer', 'Ignore');
        ignoreBtn.addEventListener('click', async () => {
          ignoreBtn.disabled = true;
          try {
            await ignoreCommerceEvent(company.id, ev.id);
            openEventId = null;
            await refresh();
          } catch (error: unknown) {
            ignoreBtn.disabled = false;
            setStatus(statusEl, errMsg(error, t('Kunne ikke ignorere.', 'Could not ignore.')), 'error');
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
      amtSpan.textContent = ev.currency === 'NOK' ? kr(ev.net_amount) : `${ev.net_amount} ${ev.currency}`;

      const badge = eventStatusBadge(ev);
      const pill = document.createElement('span');
      pill.className = 'oppgjor-sync-pill';
      pill.dataset.tone = badge.tone;
      pill.textContent = badge.label;

      figs.append(amtSpan, pill);
      summary.append(main, figs);

      const drawer = document.createElement('div');
      drawer.className = 'oppgjor-sync-drawer';
      drawer.hidden = !isOpen;

      const toggleDrawer = (): void => {
        if (openEventId === ev.id) {
          openEventId = null;
          drawer.hidden = true;
          summary.setAttribute('aria-expanded', 'false');
        } else {
          openEventId = ev.id;
          renderEvents();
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
        void renderDrawerContent(drawer, ev);
      }
    }
  }

  async function refresh(): Promise<number> {
    const company = deps.getCompany();
    clearStatus(statusEl);
    const connIdVal = connFilterSelect.value ? Number(connFilterSelect.value) : undefined;
    try {
      const [connRes, evRes] = await Promise.all([
        listCommerceConnections(company.id),
        listCommerceEvents(company.id, {
          status: statusFilterSelect.value || 'open',
          connection_id: connIdVal,
        }),
      ]);
      connections = connRes.connections;
      events = evRes.events;
      populateConnectionFilter();
      updateToolbarVisibility(evRes.counts);
      renderEvents();
      return (
        (evRes.counts.pending ?? 0) + (evRes.counts.needs_review ?? 0) + (evRes.counts.error ?? 0)
      );
    } catch (error: unknown) {
      setStatus(
        statusEl,
        errMsg(error, t('Kunne ikke hente synkroniserte oppgjør.', 'Could not load synced settlements.')),
        'error',
      );
      return 0;
    }
  }

  async function handleSyncAll(): Promise<void> {
    const company = deps.getCompany();
    const selectedId = connFilterSelect.value ? Number(connFilterSelect.value) : null;
    const targets = connections.filter(
      (c) =>
        c.supports_polling &&
        c.status !== 'paused' &&
        (selectedId === null || c.id === selectedId),
    );
    if (targets.length === 0) return;
    clearStatus(statusEl);
    btnSyncNow.disabled = true;
    const prevText = btnSyncNow.textContent ?? '';
    btnSyncNow.textContent = t('Synkroniserer …', 'Syncing …');
    let created = 0;
    let autoBooked = 0;
    const errs: string[] = [];
    for (const conn of targets) {
      try {
        const res = await syncCommerceConnection(company.id, conn.id);
        created += res.created_count;
        autoBooked += res.auto_booked_count;
      } catch (error: unknown) {
        errs.push(`${conn.display_name}: ${errMsg(error, t('feilet', 'failed'))}`);
      }
    }
    btnSyncNow.disabled = false;
    btnSyncNow.textContent = prevText;
    await refresh();
    if (errs.length > 0) {
      setStatus(statusEl, errs.join(' · '), 'error');
    } else if (created > 0) {
      setStatus(
        statusEl,
        t(
          `Hentet ${created} nye oppgjør${autoBooked > 0 ? ` (${autoBooked} bokført automatisk)` : ''}.`,
          `Fetched ${created} new settlements${autoBooked > 0 ? ` (${autoBooked} auto-booked)` : ''}.`,
        ),
        'ok',
      );
    } else {
      setStatus(statusEl, t('Ingen nye oppgjør funnet.', 'No new settlements found.'), 'ok');
    }
  }

  async function handleBookAll(): Promise<void> {
    const company = deps.getCompany();
    const selectedId = connFilterSelect.value ? Number(connFilterSelect.value) : undefined;
    clearStatus(statusEl);
    btnBookAll.disabled = true;
    try {
      const outcome = await bookAllReadyCommerceEvents(company.id, selectedId);
      await refresh();
      if (outcome.booked_count > 0) {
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
      } else {
        setStatus(
          statusEl,
          t(
            'Ingen klare oppgjør kunne bokføres automatisk (kontroller eventuelle varsler).',
            'No ready settlements could be booked automatically (check any warnings).',
          ),
          'error',
        );
      }
    } catch (error: unknown) {
      setStatus(
        statusEl,
        errMsg(error, t('Kunne ikke bokføre alle oppgjør.', 'Could not bulk-book settlements.')),
        'error',
      );
    } finally {
      btnBookAll.disabled = false;
    }
  }

  function wire(): void {
    const params = new URLSearchParams(window.location.search);
    const initialConn = params.get('kobling');
    if (initialConn) {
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
