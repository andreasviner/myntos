/** Varetelling på `/lager/`: skjemaet, resultatet og listene fra tidligere tellinger. */

import { ApiError, type Company, type Product } from './api';
import {
  listStockCounts,
  runStocktake,
  type StockCount,
  type StockCountLine,
  type StockOverview,
  type StocktakePayload,
  type StocktakeResponse,
} from './api_erp';
import { refreshAfterWrite } from './async_guards';
import { el, setStatus, show } from './dom';
import { formatStockQty } from './erp';
import { formatDecimalInput, formatPriceInput, isoDate, kroner, todayIso } from './format';
import { t } from './i18n';
import { parseStocktakeItems } from './lager_forms';

/** Read afresh on every use, because the page loads them again after each change. */
export interface StocktakeContext {
  company: () => Company;
  products: () => Product[];
  overview: () => StockOverview | null;
  /** Loads the stock levels again after a count. */
  refreshStock: () => Promise<void>;
}

const CONFIRMATION_NEEDED = 'stocktake_reconciliation_confirmation_required';

/** How a line's value was calculated, which the count list has to say. */
export function valuationLabel(valuation: string): string {
  switch (valuation) {
    case 'vektet_snitt':
      return t('Gjennomsnittskost', 'Average cost');
    case 'fifo':
      return t('FIFO', 'FIFO');
    default:
      return t('Oppgitt kostpris', 'Cost entered');
  }
}

/** The line that names a saved count: day, place, value, and how it went. */
export function countSummary(count: StockCount): string {
  const items = count.lines.length;
  const parts = [
    isoDate(count.counted_on),
    count.warehouse_name,
    items === 1 ? t('1 vare', '1 item') : t(`${items} varer`, `${items} items`),
    kroner(count.counted_value_nok),
  ];
  if (count.reversed) parts.push(t('reversert', 'reversed'));
  else if (count.lines.every((line) => Number(line.book_qty) === Number(line.counted_qty)))
    parts.push(t('alt stemte', 'everything matched'));
  return parts.join(' · ');
}

/** Who counted, the reference and the voucher, under the summary. */
export function countDetails(count: StockCount): string {
  const parts = [count.reference];
  if (count.counted_by !== null)
    parts.push(t(`registrert av ${count.counted_by}`, `recorded by ${count.counted_by}`));
  if (count.voucher_no !== null)
    parts.push(t(`bilag LAGER ${count.voucher_no}`, `voucher LAGER ${count.voucher_no}`));
  return parts.join(' · ');
}

function cell(text: string, numeric = false): HTMLTableCellElement {
  const td = document.createElement('td');
  if (numeric) td.className = 'num';
  td.textContent = text;
  return td;
}

/** Always there for screen readers; only the first row shows it when the rows are columns. */
function labelled(text: string, input: HTMLInputElement): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = 'st-field';
  const name = document.createElement('span');
  name.textContent = text;
  label.append(name, input);
  return label;
}

function countRow(line: StockCountLine): HTMLTableRowElement {
  const tr = document.createElement('tr');
  tr.append(
    cell(`${line.product_number} - ${line.product_name}`),
    cell(`${formatStockQty(line.counted_qty)} ${line.unit}`, true),
    cell(kroner(line.unit_cost), true),
    cell(valuationLabel(line.valuation)),
    cell(kroner(line.counted_value_nok), true),
  );
  return tr;
}

function countTable(count: StockCount): HTMLElement {
  const table = document.createElement('table');
  table.className = 'data';
  const headings: Array<[string, boolean]> = [
    [t('Produkt', 'Product'), false],
    [t('Talt', 'Counted'), true],
    [t('Enhetskost', 'Unit cost'), true],
    [t('Beregnet med', 'Calculated with'), false],
    [t('Verdi', 'Value'), true],
  ];
  const headRow = document.createElement('tr');
  for (const [text, numeric] of headings) {
    const th = document.createElement('th');
    th.scope = 'col';
    if (numeric) th.className = 'num';
    th.textContent = text;
    headRow.append(th);
  }
  const head = document.createElement('thead');
  head.append(headRow);
  const body = document.createElement('tbody');
  for (const line of count.lines) body.append(countRow(line));
  const total = document.createElement('tr');
  const label = document.createElement('th');
  label.scope = 'row';
  label.colSpan = 4;
  label.textContent = t('Sum', 'Total');
  const sum = document.createElement('td');
  sum.className = 'num';
  const strong = document.createElement('strong');
  strong.textContent = kroner(count.counted_value_nok);
  sum.append(strong);
  total.append(label, sum);
  const foot = document.createElement('tfoot');
  foot.append(total);
  table.append(head, body, foot);
  const scroll = document.createElement('div');
  scroll.className = 'table-scroll';
  scroll.append(table);
  return scroll;
}

export function countCard(count: StockCount): HTMLDetailsElement {
  const card = document.createElement('details');
  card.className = 'st-count';
  const summary = document.createElement('summary');
  summary.textContent = countSummary(count);
  const details = document.createElement('p');
  details.className = 'st-count-details';
  details.textContent = countDetails(count);
  card.append(summary, details, countTable(count));
  return card;
}

export interface StocktakeSection {
  /** The first empty line and today's date, once the products are loaded. */
  start: () => void;
  /** Fetches and shows the saved counts. */
  loadCounts: () => Promise<void>;
}

export function initStocktake(context: StocktakeContext): StocktakeSection {
  const form = el<HTMLFormElement>('#stocktake-form');
  const status = el<HTMLParagraphElement>('#stocktake-status');
  const lines = el<HTMLDivElement>('#st-lines');
  const confirmBox = el<HTMLDivElement>('#st-confirm');
  const buttons = ['#st-submit', '#st-save-only', '#st-adjust'].map((id) => el<HTMLButtonElement>(id));
  let waiting: StocktakePayload | null = null;

  function addRow(productId?: number, countedQty?: string, unitCost?: string): void {
    const row = document.createElement('div');
    row.className = 'line-row';

    const product = document.createElement('select');
    product.dataset.role = 'product';
    product.setAttribute('aria-label', t('Produkt', 'Product'));
    for (const item of context.products())
      product.append(new Option(`${item.product_number} - ${item.name}`, String(item.id)));
    if (productId !== undefined) product.value = String(productId);

    const quantity = document.createElement('input');
    quantity.type = 'text';
    quantity.inputMode = 'decimal';
    quantity.dataset.role = 'qty';
    quantity.value = countedQty !== undefined ? formatDecimalInput(countedQty) : '0';

    const cost = document.createElement('input');
    cost.type = 'text';
    cost.inputMode = 'decimal';
    cost.dataset.role = 'cost';
    if (unitCost !== undefined) cost.value = formatPriceInput(unitCost);

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn btn-ghost btn-small';
    remove.textContent = t('Fjern', 'Remove');
    remove.addEventListener('click', () => row.remove());

    row.append(
      product,
      labelled(t('Talt antall', 'Counted qty'), quantity),
      labelled(t('Enhetskost (kr)', 'Unit cost (NOK)'), cost),
      remove,
    );
    lines.append(row);
  }

  function prefill(): void {
    const warehouse = Number(el<HTMLSelectElement>('#st-warehouse').value);
    const stock = (context.overview()?.rows ?? []).filter((row) => row.warehouse_id === warehouse);
    lines.replaceChildren();
    if (stock.length === 0) addRow();
    for (const row of stock) addRow(row.product_id, row.on_hand_qty, row.unit_cost);
  }

  function showResult(result: StocktakeResponse): void {
    const voucher = result.posted_to_ledger
      ? t(
          `Bokført i regnskapet som bilag ${result.journal_id ?? 'LAGER'} #${result.voucher_no ?? ''}.`,
          `Posted to the accounts as voucher ${result.journal_id ?? 'LAGER'} #${result.voucher_no ?? ''}.`,
        )
      : t('Ingen regnskapsføring opprettet.', 'No accounting entry created.');
    const book = kroner(result.total_book_value_nok);
    const counted = kroner(result.total_counted_value_nok);
    const difference = kroner(result.total_variance_value_nok);
    el('#st-result-summary').textContent = `${t(
      `Bokført verdi: ${book} | Talt verdi: ${counted} | Avvik: ${difference}.`,
      `Book value: ${book} | Counted value: ${counted} | Variance: ${difference}.`,
    )} ${voucher}`;
    el('#st-result-body').replaceChildren(
      ...result.lines.map((line) => {
        const tr = document.createElement('tr');
        tr.append(
          cell(`${line.product_number} - ${line.product_name}`),
          cell(formatStockQty(line.book_qty), true),
          cell(formatStockQty(line.counted_qty), true),
          cell(formatStockQty(line.variance_qty), true),
          cell(kroner(line.variance_value_nok), true),
        );
        return tr;
      }),
    );
    show(el('#stocktake-result'), true);
  }

  async function loadCounts(): Promise<void> {
    const counts = await listStockCounts(context.company().id);
    el('#st-counts-list').replaceChildren(...counts.map(countCard));
    show(el('#st-counts'), counts.length > 0);
  }

  async function send(payload: StocktakePayload): Promise<void> {
    show(confirmBox, false);
    setStatus(status, '');
    for (const button of buttons) button.disabled = true;
    try {
      const result = await runStocktake(context.company().id, payload);
      waiting = null;
      showResult(result);
      await refreshAfterWrite(
        async () => {
          await Promise.all([context.refreshStock(), loadCounts()]);
        },
        status,
        t('Varetellingen er fullført.', 'Stocktake completed.'),
      );
    } catch (error: unknown) {
      if (error instanceof ApiError && error.code === CONFIRMATION_NEEDED) {
        waiting = payload;
        el('#st-confirm-text').textContent = error.message;
        show(confirmBox, true);
        return;
      }
      setStatus(
        status,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke fullføre varetelling.', 'Could not complete stocktake.'),
      );
    } finally {
      for (const button of buttons) button.disabled = false;
    }
  }

  el('#st-add-row').addEventListener('click', () => addRow());
  el('#st-prefill').addEventListener('click', prefill);
  // What was asked about is no longer what the form says.
  form.addEventListener('input', () => {
    waiting = null;
    show(confirmBox, false);
  });
  el('#st-save-only').addEventListener('click', () => {
    if (waiting !== null) void send({ ...waiting, post_to_ledger: false });
  });
  el('#st-adjust').addEventListener('click', () => {
    if (waiting !== null) void send({ ...waiting, confirm_ledger_reconciliation: true });
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const items = parseStocktakeItems(
      Array.from(lines.querySelectorAll<HTMLElement>('.line-row')).map((row) => ({
        productId: Number(row.querySelector<HTMLSelectElement>('[data-role="product"]')?.value),
        qtyRaw: row.querySelector<HTMLInputElement>('[data-role="qty"]')?.value ?? '0',
        costRaw: row.querySelector<HTMLInputElement>('[data-role="cost"]')?.value ?? '',
      })),
    );
    if (!items.ok) {
      setStatus(status, items.error);
      return;
    }
    void send({
      warehouse_id: Number(data.get('warehouse_id')),
      counted_on: String(data.get('counted_on') ?? todayIso()),
      reference: String(data.get('reference') ?? '').trim() || null,
      post_to_ledger: data.get('post_to_ledger') === 'on',
      items: items.value,
    });
  });

  return {
    start: () => {
      el<HTMLInputElement>('#st-date').value = todayIso();
      addRow();
    },
    loadCounts,
  };
}
