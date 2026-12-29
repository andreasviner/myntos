/**
 * Purchase orders and goods receipt (`Innkjøpsordrer og varemottak`) section
 * controller for `/lager/`.
 *
 * Mirrors `lager_varetelling.ts` so `lager_controller.ts` stays focused and
 * well below the frontend file-size soft cap.
 */

import { isZeroDecimal } from './amount';
import { ApiError, type Company, type Product } from './api';
import {
  createPurchaseOrder,
  fetchPurchaseOrderPdf,
  receivePurchaseOrder,
  updatePurchaseOrderStatus,
  type PurchaseOrder,
} from './api_erp';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from './async_guards';
import { el, setStatus, show, triggerBlobDownload } from './dom';
import { PO_STATUS_LABELS, formatStockQty } from './erp';
import { formatDecimalInput, formatPriceInput, isoDate, kroner, todayIso } from './format';
import { t } from './i18n';
import { parsePurchaseOrderLines, parseReceiptLines } from './lager_forms';

export interface PurchaseOrdersContext {
  company: () => Company;
  products: () => Product[];
  orders: () => PurchaseOrder[];
  mayWrite: () => boolean;
  pageStatus: HTMLParagraphElement;
  fillSelect: (
    select: HTMLSelectElement,
    items: Array<{ value: string; label: string }>,
    placeholder?: string,
  ) => void;
  refreshAll: () => Promise<void>;
}

export interface PurchaseOrdersSection {
  render: () => void;
  addLineRow: () => void;
  syncOpenReceipt: () => void;
  form: HTMLFormElement;
}

export function initPurchaseOrders(ctx: PurchaseOrdersContext): PurchaseOrdersSection {
  const poBody = el<HTMLTableSectionElement>('#po-body');
  const poEmpty = el<HTMLParagraphElement>('#po-empty');
  const poForm = el<HTMLFormElement>('#po-form');
  const poStatus = el<HTMLParagraphElement>('#po-status');
  const poLinesHost = el<HTMLDivElement>('#po-lines');
  const receiptCard = el<HTMLDivElement>('#receipt-card');
  const receiptForm = el<HTMLFormElement>('#receipt-form');
  const receiptCancelBtn = el<HTMLButtonElement>('#receipt-cancel');
  const receiptStatus = el<HTMLParagraphElement>('#receipt-status');
  const receiptLinesHost = el<HTMLDivElement>('#receipt-lines');

  let receivingPo: PurchaseOrder | null = null;
  let receivingSubmitInFlight = false;

  function openReceiptPanel(po: PurchaseOrder): void {
    if (receivingSubmitInFlight) return;
    receivingPo = po;
    el('#receipt-title').textContent =
      `Registrer varemottak for IO-${po.po_number} (${po.supplier_name})`;
    el<HTMLInputElement>('#receipt-date').value = todayIso();
    setStatus(receiptStatus, '');
    receiptLinesHost.replaceChildren();

    for (const ln of po.lines) {
      if (isZeroDecimal(ln.remaining_qty) || ln.remaining_qty.trim().startsWith('-')) continue;
      const row = document.createElement('div');
      row.className = 'line-row';
      row.dataset.lineId = String(ln.id);

      const label = document.createElement('div');
      const strong = document.createElement('strong');
      strong.setAttribute('data-no-translate', '');
      strong.textContent = ln.description;
      const sub = document.createElement('span');
      sub.className = 'subtext';
      sub.textContent = `Gjenstår: ${formatStockQty(ln.remaining_qty)} av ${formatStockQty(ln.ordered_qty)}`;
      label.append(strong, sub);

      const qtyWrap = document.createElement('label');
      qtyWrap.className = 'field';
      const qtySpan = document.createElement('span');
      qtySpan.textContent = 'Mottar nå';
      const qtyInput = document.createElement('input');
      qtyInput.type = 'text';
      qtyInput.inputMode = 'decimal';
      qtyInput.dataset.role = 'qty';
      qtyInput.value = formatDecimalInput(ln.remaining_qty);
      qtyWrap.append(qtySpan, qtyInput);

      const costWrap = document.createElement('label');
      costWrap.className = 'field';
      const costSpan = document.createElement('span');
      costSpan.textContent = 'Enhetskost';
      const costInput = document.createElement('input');
      costInput.type = 'text';
      costInput.inputMode = 'decimal';
      costInput.dataset.role = 'cost';
      costInput.value = formatPriceInput(ln.unit_price);
      costWrap.append(costSpan, costInput);

      row.append(label, qtyWrap, costWrap);
      receiptLinesHost.append(row);
    }
    show(receiptCard, true);
    receiptCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function render(): void {
    const orders = ctx.orders();
    const company = ctx.company();
    poBody.replaceChildren();
    for (const po of orders) {
      const tr = document.createElement('tr');

      const numTd = document.createElement('td');
      numTd.setAttribute('data-no-translate', '');
      numTd.textContent = `IO-${po.po_number}`;
      const supTd = document.createElement('td');
      supTd.setAttribute('data-no-translate', '');
      supTd.textContent = po.supplier_name;
      const whTd = document.createElement('td');
      whTd.setAttribute('data-no-translate', '');
      whTd.textContent = `${po.warehouse_code} - ${po.warehouse_name}`;
      const dateTd = document.createElement('td');
      dateTd.textContent = isoDate(po.order_date);
      const expTd = document.createElement('td');
      expTd.textContent = po.expected_date ? isoDate(po.expected_date) : '-';
      const totalTd = document.createElement('td');
      totalTd.className = 'num';
      totalTd.textContent = `${kroner(po.net_total)} (${po.currency})`;
      const statusTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = PO_STATUS_LABELS[po.status] ?? po.status;
      statusTd.append(badge);

      const actTd = document.createElement('td');
      const wrap = document.createElement('div');
      wrap.className = 'row-actions';

      const pdfBtn = document.createElement('button');
      pdfBtn.type = 'button';
      pdfBtn.className = 'btn-link';
      pdfBtn.textContent = 'Last ned PDF';
      pdfBtn.addEventListener('click', () => {
        if (pdfBtn.disabled) return;
        pdfBtn.disabled = true;
        void fetchPurchaseOrderPdf(company.id, po.id)
          .then((blob) => triggerBlobDownload(blob, `innkjopsordre-IO-${po.po_number}.pdf`))
          .catch((err: unknown) =>
            setStatus(
              ctx.pageStatus,
              err instanceof ApiError ? err.message : 'Kunne ikke laste ned PDF.',
            ),
          )
          .finally(() => {
            pdfBtn.disabled = false;
          });
      });
      wrap.append(pdfBtn);

      if (ctx.mayWrite()) {
        if (po.status === 'utkast') {
          const sendBtn = document.createElement('button');
          sendBtn.type = 'button';
          sendBtn.className = 'btn-link';
          sendBtn.textContent = 'Marker sendt';
          sendBtn.addEventListener('click', () => {
            if (!ctx.mayWrite() || sendBtn.disabled) return;
            sendBtn.disabled = true;
            void updatePurchaseOrderStatus(company.id, po.id, 'sendt')
              .then(() =>
                refreshSafely(ctx.refreshAll, () =>
                  setStatus(ctx.pageStatus, refreshFailedNotice(), 'ok'),
                ),
              )
              .catch((err: unknown) => {
                sendBtn.disabled = false;
                setStatus(
                  ctx.pageStatus,
                  err instanceof ApiError ? err.message : 'Kunne ikke oppdatere status.',
                );
              });
          });
          wrap.append(sendBtn);
        }
        if (po.status === 'utkast' || po.status === 'sendt' || po.status === 'delvis_mottatt') {
          const recBtn = document.createElement('button');
          recBtn.type = 'button';
          recBtn.className = 'btn-link';
          recBtn.textContent = 'Registrer varemottak';
          recBtn.addEventListener('click', () => openReceiptPanel(po));
          wrap.append(recBtn);
        }
        if (po.status === 'utkast' || po.status === 'sendt') {
          const cancelBtn = document.createElement('button');
          cancelBtn.type = 'button';
          cancelBtn.className = 'btn-link';
          cancelBtn.textContent = 'Kanseller';
          cancelBtn.addEventListener('click', () => {
            if (!ctx.mayWrite() || cancelBtn.disabled) return;
            if (
              !window.confirm(
                t(
                  `Kansellere innkjøpsordre IO-${po.po_number}?`,
                  `Cancel purchase order PO-${po.po_number}?`,
                ),
              )
            )
              return;
            cancelBtn.disabled = true;
            void updatePurchaseOrderStatus(company.id, po.id, 'kansellert')
              .then(() =>
                refreshSafely(ctx.refreshAll, () =>
                  setStatus(ctx.pageStatus, refreshFailedNotice(), 'ok'),
                ),
              )
              .catch((err: unknown) => {
                cancelBtn.disabled = false;
                setStatus(
                  ctx.pageStatus,
                  err instanceof ApiError ? err.message : 'Kunne ikke kansellere.',
                );
              });
          });
          wrap.append(cancelBtn);
        }
      }

      actTd.append(wrap);
      tr.append(numTd, supTd, whTd, dateTd, expTd, totalTd, statusTd, actTd);
      poBody.append(tr);
    }
    show(poEmpty, orders.length === 0);
  }

  function addLineRow(): void {
    const row = document.createElement('div');
    row.className = 'line-row';
    const products = ctx.products();

    const prodSel = document.createElement('select');
    prodSel.dataset.role = 'product';
    prodSel.setAttribute('aria-label', t('Produkt (valgfritt)', 'Product (optional)'));
    ctx.fillSelect(
      prodSel,
      products.map((p) => ({ value: String(p.id), label: `${p.product_number} - ${p.name}` })),
      'Valgfritt produkt …',
    );

    const descInput = document.createElement('input');
    descInput.type = 'text';
    descInput.placeholder = 'Varebeskrivelse';
    descInput.setAttribute('aria-label', t('Varebeskrivelse', 'Item description'));
    descInput.required = true;
    descInput.dataset.role = 'description';

    const qtyInput = document.createElement('input');
    qtyInput.type = 'text';
    qtyInput.inputMode = 'decimal';
    qtyInput.value = '1';
    qtyInput.placeholder = 'Antall';
    qtyInput.setAttribute('aria-label', t('Antall', 'Quantity'));
    qtyInput.dataset.role = 'qty';

    const priceInput = document.createElement('input');
    priceInput.type = 'text';
    priceInput.inputMode = 'decimal';
    priceInput.value = '0,00';
    priceInput.placeholder = 'Pris';
    priceInput.setAttribute('aria-label', t('Enhetspris', 'Unit price'));
    priceInput.dataset.role = 'price';

    prodSel.addEventListener('change', () => {
      const found = ctx.products().find((p) => String(p.id) === prodSel.value);
      if (found) {
        descInput.value = found.name;
        priceInput.value = formatPriceInput(found.cost_price ?? found.unit_price);
      }
    });

    const rmBtn = document.createElement('button');
    rmBtn.type = 'button';
    rmBtn.className = 'btn btn-ghost btn-small';
    rmBtn.textContent = 'Fjern';
    rmBtn.addEventListener('click', () => row.remove());

    row.append(prodSel, descInput, qtyInput, priceInput, rmBtn);
    poLinesHost.append(row);
  }

  function syncOpenReceipt(): void {
    if (receivingPo === null) return;
    const updatedPo = ctx.orders().find((po) => po.id === receivingPo?.id);
    const stillOpen =
      updatedPo !== undefined &&
      (updatedPo.status === 'utkast' ||
        updatedPo.status === 'sendt' ||
        updatedPo.status === 'delvis_mottatt');
    if (!stillOpen) {
      receivingPo = null;
      show(receiptCard, false);
    } else {
      receivingPo = updatedPo;
    }
  }

  el('#po-add-line').addEventListener('click', addLineRow);
  receiptCancelBtn.addEventListener('click', () => {
    if (receivingSubmitInFlight) return;
    receivingPo = null;
    show(receiptCard, false);
  });

  poForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const submit = poForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(poStatus, '');
    const data = new FormData(poForm);
    const supplierId = Number(data.get('supplier_id'));
    const warehouseId = Number(data.get('warehouse_id'));
    if (!Number.isInteger(supplierId) || supplierId <= 0) {
      setStatus(poStatus, t('Velg en leverandør først.', 'Select a supplier first.'));
      return;
    }
    if (!Number.isInteger(warehouseId) || warehouseId <= 0) {
      setStatus(poStatus, t('Velg et mottakslager først.', 'Select a receiving warehouse first.'));
      return;
    }
    const lineEls = Array.from(poLinesHost.querySelectorAll<HTMLElement>('.line-row'));
    const parsedLines = parsePurchaseOrderLines(
      lineEls.map((row) => ({
        productVal: row.querySelector<HTMLSelectElement>('[data-role="product"]')?.value ?? '',
        description: row.querySelector<HTMLInputElement>('[data-role="description"]')?.value ?? '',
        qtyRaw: row.querySelector<HTMLInputElement>('[data-role="qty"]')?.value ?? '1',
        priceRaw: row.querySelector<HTMLInputElement>('[data-role="price"]')?.value ?? '0',
      })),
    );
    if (!parsedLines.ok) {
      setStatus(poStatus, parsedLines.error);
      return;
    }
    if (submit) submit.disabled = true;
    void createPurchaseOrder(ctx.company().id, {
      supplier_id: supplierId,
      warehouse_id: warehouseId,
      order_date: String(data.get('order_date') ?? '').trim() || todayIso(),
      expected_date: String(data.get('expected_date') ?? '').trim() || null,
      notes: String(data.get('notes') ?? '').trim() || null,
      lines: parsedLines.value,
    })
      .then(async (created) => {
        poForm.reset();
        el<HTMLInputElement>('#po-date').value = todayIso();
        poLinesHost.replaceChildren();
        addLineRow();
        await refreshAfterWrite(
          ctx.refreshAll,
          poStatus,
          `Innkjøpsordre IO-${created.po_number} er opprettet.`,
        );
      })
      .catch((err: unknown) =>
        setStatus(
          poStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke opprette innkjøpsordre.',
        ),
      )
      .finally(() => {
        if (submit) submit.disabled = false;
      });
  });

  receiptForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayWrite() || receivingPo === null || receivingSubmitInFlight) return;
    const submit = receiptForm.querySelector<HTMLButtonElement>('button[type="submit"]');
    if (submit?.disabled) return;
    setStatus(receiptStatus, '');
    const data = new FormData(receiptForm);
    const rows = Array.from(receiptLinesHost.querySelectorAll<HTMLElement>('.line-row'));
    const parsedRec = parseReceiptLines(
      rows.map((row) => ({
        lineId: Number(row.dataset.lineId),
        qtyRaw: row.querySelector<HTMLInputElement>('[data-role="qty"]')?.value ?? '',
        costRaw: row.querySelector<HTMLInputElement>('[data-role="cost"]')?.value ?? '',
      })),
    );
    if (!parsedRec.ok) {
      setStatus(receiptStatus, parsedRec.error);
      return;
    }
    const targetPoId = receivingPo.id;
    receivingSubmitInFlight = true;
    if (submit) submit.disabled = true;
    receiptCancelBtn.disabled = true;
    void receivePurchaseOrder(ctx.company().id, targetPoId, {
      received_on: String(data.get('received_on') ?? '').trim() || todayIso(),
      reference: String(data.get('reference') ?? '').trim() || null,
      batch_number: String(data.get('batch_number') ?? '').trim() || null,
      lines: parsedRec.value,
    })
      .then(async (res) => {
        if (receivingPo?.id === targetPoId) {
          receivingPo = null;
          show(receiptCard, false);
        }
        await refreshAfterWrite(
          ctx.refreshAll,
          ctx.pageStatus,
          `Varemottak registrert på IO-${res.purchase_order.po_number} (${res.movements.length} lagerbevegelser).`,
        );
      })
      .catch((err: unknown) =>
        setStatus(
          receiptStatus,
          err instanceof ApiError ? err.message : 'Kunne ikke registrere varemottak.',
        ),
      )
      .finally(() => {
        receivingSubmitInFlight = false;
        if (submit) submit.disabled = false;
        receiptCancelBtn.disabled = false;
      });
  });

  return { render, addLineRow, syncOpenReceipt, form: poForm };
}
