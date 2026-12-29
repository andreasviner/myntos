/**
 * Interactive page controller extracted from `lager.astro`.
 *
 * Manages multi-warehouse stock overview, product stock settings, movements
 * and transfers, delegating purchase orders (`lager_po.ts`) and stocktaking
 * (`lager_varetelling.ts`) to focused sub-modules.
 */

import {
  ApiError,
  listParties,
  listProducts,
  type Company,
  type Party,
  type Product,
} from './api';
import {
  createStockMovement,
  createWarehouse,
  deleteWarehouse,
  fetchPickListPdf,
  getLagerOverview,
  listPurchaseOrders,
  listWarehouses,
  transferStock,
  updateWarehouse,
  upsertStockSettings,
  type PurchaseOrder,
  type StockOverview,
  type Warehouse,
} from './api_erp';
import {
  createRequestSequence,
  refreshAfterWrite,
  refreshFailedNotice,
  refreshSafely,
  runLatest,
} from './async_guards';
import { currentCompany, loadCompanies } from './company';
import { el, setStatus, show, triggerBlobDownload } from './dom';
import { VALUATION_METHOD_LABELS, formatStockQty, stockHealthBadge } from './erp';
import { kroner, todayIso } from './format';
import { t } from './i18n';
import { parseStockMovementForm, parseStockSettingsForm } from './lager_forms';
import { initPurchaseOrders } from './lager_po';
import { initStocktake } from './lager_varetelling';
import { canInCompany, loadSession, redirectToLogin } from './session';

export function mountLagerPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const filterWarehouse = el<HTMLSelectElement>('#filter-warehouse');
  const filterLowStock = el<HTMLInputElement>('#filter-low-stock');
  const stockBody = el<HTMLTableSectionElement>('#stock-body');
  const stockEmpty = el<HTMLDivElement>('#stock-empty');
  const warehousesBody = el<HTMLTableSectionElement>('#warehouses-body');
  const warehousesEmpty = el<HTMLParagraphElement>('#warehouses-empty');

  const settingsForm = el<HTMLFormElement>('#settings-form');
  const settingsStatus = el<HTMLParagraphElement>('#settings-status');
  const movementForm = el<HTMLFormElement>('#movement-form');
  const movementStatus = el<HTMLParagraphElement>('#movement-status');
  const movKind = el<HTMLSelectElement>('#mov-kind');
  const warehouseForm = el<HTMLFormElement>('#warehouse-form');
  const warehouseStatus = el<HTMLParagraphElement>('#warehouse-status');

  let company: Company;
  let warehouses: Warehouse[] = [];
  let products: Product[] = [];
  let suppliers: Party[] = [];
  let overview: StockOverview | null = null;
  let orders: PurchaseOrder[] = [];
  const overviewSeq = createRequestSequence();
  const refreshAllSeq = createRequestSequence();

  function safeFilenamePart(raw: string | number): string {
    return String(raw).replace(/[^a-zA-Z0-9._-]/g, '_') || 'lager';
  }

  function mayWrite(): boolean {
    return canInCompany(company, 'ledger:write');
  }

  function fillSelect(
    select: HTMLSelectElement,
    items: Array<{ value: string; label: string }>,
    placeholder?: string,
  ): void {
    const prev = select.value;
    select.replaceChildren();
    if (placeholder !== undefined) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = placeholder;
      select.append(opt);
    }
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
    const whOpts = warehouses.map((w) => ({ value: String(w.id), label: `${w.code} - ${w.name}` }));
    const prodOpts = products.map((p) => ({
      value: String(p.id),
      label: `${p.product_number} - ${p.name}`,
    }));
    const supOpts = suppliers.map((s) => ({ value: String(s.id), label: s.name }));

    fillSelect(filterWarehouse, whOpts, 'Alle lagersteder');
    fillSelect(el<HTMLSelectElement>('#mov-warehouse'), whOpts);
    fillSelect(el<HTMLSelectElement>('#mov-to-warehouse'), whOpts);
    fillSelect(el<HTMLSelectElement>('#po-warehouse'), whOpts);
    fillSelect(el<HTMLSelectElement>('#st-warehouse'), whOpts);
    fillSelect(el<HTMLSelectElement>('#settings-product'), prodOpts);
    fillSelect(el<HTMLSelectElement>('#mov-product'), prodOpts);
    fillSelect(el<HTMLSelectElement>('#po-supplier'), supOpts, 'Velg leverandør …');
  }

  function renderOverview(): void {
    if (overview === null) return;
    el('#kpi-value').textContent = kroner(overview.total_inventory_value_nok);
    el('#kpi-warehouses').textContent = String(overview.warehouse_count);
    el('#kpi-skus').textContent = String(overview.tracked_sku_count);
    el('#kpi-low').textContent = String(overview.low_stock_count);
    el('#kpi-low-card').classList.toggle('is-warn', overview.low_stock_count > 0);

    stockBody.replaceChildren();
    for (const row of overview.rows) {
      const tr = document.createElement('tr');

      const whTd = document.createElement('td');
      whTd.setAttribute('data-no-translate', '');
      whTd.textContent = `${row.warehouse_code} - ${row.warehouse_name}`;

      const prodTd = document.createElement('td');
      prodTd.setAttribute('data-no-translate', '');
      const name = document.createElement('strong');
      name.textContent = row.product_name;
      const num = document.createElement('span');
      num.className = 'subtext';
      num.textContent = row.product_number;
      prodTd.append(name, num);

      const locTd = document.createElement('td');
      const locText = [row.sku_location, row.barcode].filter(Boolean).join(' / ');
      if (locText) locTd.setAttribute('data-no-translate', '');
      locTd.textContent = locText || '-';

      const qtyTd = document.createElement('td');
      qtyTd.className = 'num';
      qtyTd.textContent = `${formatStockQty(row.on_hand_qty)} ${row.unit}`;

      const reorderTd = document.createElement('td');
      reorderTd.className = 'num';
      reorderTd.textContent = `${formatStockQty(row.reorder_point)} ${row.unit}`;

      const methodTd = document.createElement('td');
      methodTd.textContent = VALUATION_METHOD_LABELS[row.valuation_method] ?? row.valuation_method;

      const costTd = document.createElement('td');
      costTd.className = 'num';
      costTd.textContent = kroner(row.unit_cost);

      const valTd = document.createElement('td');
      valTd.className = 'num';
      valTd.textContent = kroner(row.inventory_value_nok);

      const badgeTd = document.createElement('td');
      const health = stockHealthBadge(row);
      const badge = document.createElement('span');
      badge.className = `badge badge-${health.tone}`;
      badge.textContent = health.label;
      badgeTd.append(badge);

      tr.append(whTd, prodTd, locTd, qtyTd, reorderTd, methodTd, costTd, valTd, badgeTd);
      stockBody.append(tr);
    }
    show(stockEmpty, overview.rows.length === 0);
  }

  function renderWarehouses(): void {
    warehousesBody.replaceChildren();
    for (const wh of warehouses) {
      const tr = document.createElement('tr');

      const codeTd = document.createElement('td');
      codeTd.setAttribute('data-no-translate', '');
      codeTd.textContent = wh.code;
      const nameTd = document.createElement('td');
      nameTd.setAttribute('data-no-translate', '');
      nameTd.textContent = wh.name;
      const addrTd = document.createElement('td');
      if (wh.address) addrTd.setAttribute('data-no-translate', '');
      addrTd.textContent = wh.address ?? '-';
      const defTd = document.createElement('td');
      defTd.textContent = wh.is_default ? 'Standard' : '-';

      const actTd = document.createElement('td');
      const wrap = document.createElement('div');
      wrap.className = 'row-actions';

      const pickBtn = document.createElement('button');
      pickBtn.type = 'button';
      pickBtn.className = 'btn-link';
      pickBtn.textContent = 'Plukkliste PDF';
      pickBtn.addEventListener('click', () => {
        if (pickBtn.disabled) return;
        pickBtn.disabled = true;
        void fetchPickListPdf(company.id, wh.id)
          .then((blob) => triggerBlobDownload(blob, `plukkliste-${safeFilenamePart(wh.code)}.pdf`))
          .catch((err: unknown) =>
            setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke laste ned PDF.'),
          )
          .finally(() => {
            pickBtn.disabled = false;
          });
      });
      wrap.append(pickBtn);

      if (mayWrite()) {
        if (!wh.is_default) {
          const defBtn = document.createElement('button');
          defBtn.type = 'button';
          defBtn.className = 'btn-link';
          defBtn.textContent = 'Sett standard';
          defBtn.addEventListener('click', () => {
            if (!mayWrite() || defBtn.disabled) return;
            defBtn.disabled = true;
            void updateWarehouse(company.id, wh.id, { is_default: true })
              .then(() =>
                refreshSafely(refreshAll, () => setStatus(pageStatus, refreshFailedNotice(), 'ok')),
              )
              .catch((err: unknown) => {
                defBtn.disabled = false;
                setStatus(
                  pageStatus,
                  err instanceof ApiError ? err.message : 'Kunne ikke oppdatere.',
                );
              });
          });
          wrap.append(defBtn);
        }
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn-link';
        delBtn.textContent = 'Slett';
        delBtn.addEventListener('click', () => {
          if (!mayWrite() || delBtn.disabled) return;
          if (
            !window.confirm(
              t(`Slette lagerstedet «${wh.name}»?`, `Delete warehouse "${wh.name}"?`),
            )
          )
            return;
          delBtn.disabled = true;
          void deleteWarehouse(company.id, wh.id)
            .then(() =>
              refreshSafely(refreshAll, () => setStatus(pageStatus, refreshFailedNotice(), 'ok')),
            )
            .catch((err: unknown) => {
              delBtn.disabled = false;
              setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke slette.');
            });
        });
        wrap.append(delBtn);
      }

      actTd.append(wrap);
      tr.append(codeTd, nameTd, addrTd, defTd, actTd);
      warehousesBody.append(tr);
    }
    show(warehousesEmpty, warehouses.length === 0);
  }

  async function refreshOverviewOnly(throwOnError = false): Promise<void> {
    const whId = filterWarehouse.value ? Number(filterWarehouse.value) : undefined;
    await runLatest(
      overviewSeq,
      () =>
        getLagerOverview(company.id, {
          warehouse_id: whId,
          low_stock_only: filterLowStock.checked,
        }),
      (res) => {
        overview = res;
        renderOverview();
      },
      (err) =>
        setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke hente lagerdata.'),
      throwOnError,
    );
  }

  async function refreshAll(): Promise<void> {
    const ticket = refreshAllSeq.next();
    const [whList, prodList, partyList, poList] = await Promise.all([
      listWarehouses(company.id),
      listProducts(company.id),
      listParties(company.id),
      listPurchaseOrders(company.id),
    ]);
    if (!refreshAllSeq.isCurrent(ticket)) return;
    warehouses = whList;
    products = prodList;
    suppliers = partyList.filter((p) => p.party_type === 'leverandor');
    orders = poList;
    purchaseOrders.syncOpenReceipt();
    syncDropdowns();
    await refreshOverviewOnly(true);
    if (!refreshAllSeq.isCurrent(ticket)) return;
    renderWarehouses();
    purchaseOrders.render();
    await stocktake.loadCounts();
  }

  const purchaseOrders = initPurchaseOrders({
    company: () => company,
    products: () => products,
    orders: () => orders,
    mayWrite,
    pageStatus,
    fillSelect,
    refreshAll,
  });

  const stocktake = initStocktake({
    company: () => company,
    products: () => products,
    mayWrite,
    refreshStock: () => refreshOverviewOnly(true),
  });

  movKind.addEventListener('change', () => {
    const isTransfer = movKind.value === 'overforing';
    show(el('#mov-target-wrap'), isTransfer);
    show(el('#mov-cost-wrap'), !isTransfer);
  });

  filterWarehouse.addEventListener('change', () => void refreshOverviewOnly());
  filterLowStock.addEventListener('change', () => void refreshOverviewOnly());

  el('#download-picklist').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#download-picklist');
    if (btn.disabled) return;
    const chosenId = filterWarehouse.value ? Number(filterWarehouse.value) : warehouses[0]?.id;
    if (chosenId === undefined) {
      setStatus(pageStatus, 'Opprett minst ett lagersted før du laster ned plukkliste.');
      return;
    }
    const wh = warehouses.find((w) => w.id === chosenId);
    btn.disabled = true;
    void fetchPickListPdf(company.id, chosenId)
      .then((blob) => triggerBlobDownload(blob, `plukkliste-${safeFilenamePart(wh?.code ?? chosenId)}.pdf`))
      .catch((err: unknown) =>
        setStatus(
          pageStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke laste ned plukkliste.',
        ),
      )
      .finally(() => {
        btn.disabled = false;
      });
  });

  warehouseForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = warehouseForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(warehouseStatus, '');
    const data = new FormData(warehouseForm);
    const code = String(data.get('code') ?? '').trim();
    const name = String(data.get('name') ?? '').trim();
    if (code === '' || name === '') {
      setStatus(
        warehouseStatus,
        t(
          'Skriv inn både kode og navn for lagerstedet.',
          'Enter both a code and name for the warehouse.',
        ),
      );
      return;
    }
    if (submit) submit.disabled = true;
    void createWarehouse(company.id, {
      code,
      name,
      address: String(data.get('address') ?? '').trim() || null,
      is_default: data.get('is_default') === 'on',
    })
      .then(async (saved) => {
        warehouseForm.reset();
        await refreshAfterWrite(
          refreshAll,
          warehouseStatus,
          `Lagerstedet ${saved.name} (${saved.code}) er opprettet.`,
        );
      })
      .catch((err: unknown) =>
        setStatus(
          warehouseStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke opprette lagersted.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  settingsForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = settingsForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(settingsStatus, '');
    const parsed = parseStockSettingsForm(new FormData(settingsForm));
    if (!parsed.ok) {
      setStatus(settingsStatus, parsed.error);
      return;
    }
    if (submit) submit.disabled = true;
    void upsertStockSettings(company.id, parsed.value.productId, parsed.value.payload)
      .then(() =>
        refreshAfterWrite(
          () => refreshOverviewOnly(true),
          settingsStatus,
          'Lagerinnstillinger er lagret.',
        ),
      )
      .catch((err: unknown) =>
        setStatus(
          settingsStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke lagre innstillinger.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  movementForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite()) return;
    const submit = movementForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(movementStatus, '');
    const parsed = parseStockMovementForm(new FormData(movementForm), todayIso());
    if (!parsed.ok) {
      setStatus(movementStatus, parsed.error);
      return;
    }
    if (submit) submit.disabled = true;
    if (parsed.value.isTransfer) {
      void transferStock(company.id, parsed.value.payload)
        .then(() =>
          refreshAfterWrite(
            () => refreshOverviewOnly(true),
            movementStatus,
            'Overføring mellom lagersteder er registrert.',
          ),
        )
        .catch((err: unknown) =>
          setStatus(
            movementStatus,
            err instanceof ApiError ? err.message : 'Kunne ikke overføre varer.',
          ),
        )
        .finally(() => {
          if (submit) submit.disabled = false;
        });
      return;
    }
    void createStockMovement(company.id, parsed.value.payload)
      .then(() =>
        refreshAfterWrite(
          () => refreshOverviewOnly(true),
          movementStatus,
          'Lagerbevegelse er registrert.',
        ),
      )
      .catch((err: unknown) =>
        setStatus(
          movementStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke registrere bevegelse.',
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
      show(el('#stock-write-forms'), writable);
      show(warehouseForm, writable);
      show(purchaseOrders.form, writable);
      show(el('#stocktake-form'), writable);

      el<HTMLInputElement>('#mov-date').value = todayIso();
      el<HTMLInputElement>('#po-date').value = todayIso();

      await refreshAll();
      purchaseOrders.addLineRow();
      stocktake.start();

      show(el('#loading'), false);
      show(el('#lager-content'), true);
    } catch (err: unknown) {
      show(el('#loading'), false);
      setStatus(pageStatus, err instanceof ApiError ? err.message : 'Kunne ikke hente lagerdata.');
    }
  });
}
