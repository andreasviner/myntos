import {
  listFaktura,
  listSupplierInvoices,
  settleMultipleInvoicesFromBankLine,
  type BankLine,
  type Faktura,
  type SupplierInvoice,
} from '../api';
import { fromOre, suggestAllocation, summariseAllocations, toOre } from '../bank-rules';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  describe,
  message,
  node,
  signed,
  signedFromDecimal,
  type BankPageContext,
} from './state';

interface MultiMatchCandidate {
  id: number;
  label: string;
  meta: string;
  outstanding: string;
}

export interface MultiMatchDialogController {
  openMultiMatchDialog(line: BankLine): Promise<void>;
}

export function createMultiMatchDialog(ctx: BankPageContext): MultiMatchDialogController {
  const multiDialog = el<HTMLDialogElement>('#multi-match-dialog');
  const multiListEl = el<HTMLDivElement>('#multi-match-list');
  const multiModeWrap = el<HTMLDivElement>('#multi-match-mode-wrap');
  const multiModeSelect = el<HTMLSelectElement>('#multi-match-mode');
  const multiStatus = el<HTMLParagraphElement>('#multi-match-status');
  const multiSubmitBtn = el<HTMLButtonElement>('#multi-match-submit');

  let multiLine: BankLine | null = null;
  let multiCustomerCandidates: MultiMatchCandidate[] = [];
  let multiSupplierCandidates: MultiMatchCandidate[] = [];

  function activeMultiMode(): 'customer' | 'supplier' {
    if (multiLine?.direction === 'ut') return 'supplier';
    return multiModeSelect.value === 'supplier' ? 'supplier' : 'customer';
  }

  function activeMultiCandidates(): MultiMatchCandidate[] {
    return activeMultiMode() === 'customer' ? multiCustomerCandidates : multiSupplierCandidates;
  }

  function updateMultiTally(): void {
    if (multiLine === null) return;
    const selectedRows: { amount: string; outstanding: string }[] = [];
    for (const row of multiListEl.querySelectorAll<HTMLElement>('.alloc-row')) {
      const cb = row.querySelector<HTMLInputElement>('input[type="checkbox"]');
      const input = row.querySelector<HTMLInputElement>('input.alloc-amount');
      if (!cb || !input) continue;
      row.classList.toggle('alloc-row-selected', cb.checked);
      input.disabled = !cb.checked;
      if (cb.checked) {
        selectedRows.push({ amount: input.value, outstanding: row.dataset.outstanding ?? '0' });
      }
    }
    const summary = summariseAllocations(multiLine.amount, selectedRows);
    el('#multi-target').textContent = kroner(multiLine.amount);
    el('#multi-allocated').textContent = kroner(summary.allocatedDecimal);
    const remEl = el('#multi-remaining');
    remEl.textContent = signedFromDecimal(summary.remainingDecimal);
    remEl.classList.toggle('tally-ok', summary.isExact);
    remEl.classList.toggle('tally-err', !summary.isExact && selectedRows.length > 0);
    multiSubmitBtn.disabled = !summary.isExact;
    const overMsg = t(
      'Ett eller flere beløp er høyere enn utestående på fakturaen.',
      'One or more amounts exceed the outstanding balance on the invoice.',
    );
    if (summary.overOutstandingCount > 0) {
      setStatus(multiStatus, overMsg);
    } else if (multiStatus.textContent === overMsg) {
      setStatus(multiStatus, '');
    }
  }

  function renderMultiCandidates(): void {
    const candidates = activeMultiCandidates();
    multiListEl.replaceChildren();
    const emptyEl = el<HTMLParagraphElement>('#multi-match-empty');
    if (candidates.length === 0) {
      emptyEl.textContent =
        activeMultiMode() === 'customer'
          ? t(
              'Ingen ubetalte kundefakturaer å fordele på.',
              'No unpaid customer invoices to allocate to.',
            )
          : multiLine?.direction === 'inn'
            ? t(
                'Ingen åpne leverandørkreditnotaer å fordele på.',
                'No open supplier credit notes to allocate to.',
              )
            : t(
                'Ingen ubetalte leverandørfakturaer å fordele på.',
                'No unpaid supplier invoices to allocate to.',
              );
      show(emptyEl, true);
      show(el('#multi-match-tally'), false);
      show(el('#multi-match-desc-wrap'), false);
      multiSubmitBtn.disabled = true;
      return;
    }

    show(emptyEl, false);
    show(el('#multi-match-tally'), true);
    show(el('#multi-match-desc-wrap'), true);

    for (const candidate of candidates) {
      const row = node('div', undefined, 'alloc-row');
      row.dataset.id = String(candidate.id);
      row.dataset.outstanding = candidate.outstanding;

      const cb = node('input');
      cb.type = 'checkbox';
      cb.ariaLabel = candidate.label;

      const info = node('div', undefined, 'alloc-info');
      info.append(
        node('div', candidate.label),
        node('div', candidate.meta, 'muted alloc-meta'),
      );

      const amount = node('input', undefined, 'alloc-amount');
      amount.type = 'text';
      amount.inputMode = 'decimal';
      amount.placeholder = '0,00';
      amount.disabled = true;

      cb.addEventListener('change', () => {
        if (cb.checked && amount.value.trim() === '' && multiLine !== null) {
          const currentRows: { amount: string; outstanding: string }[] = [];
          for (const other of multiListEl.querySelectorAll<HTMLElement>('.alloc-row')) {
            if (other === row) continue;
            const ocb = other.querySelector<HTMLInputElement>('input[type="checkbox"]');
            const oin = other.querySelector<HTMLInputElement>('input.alloc-amount');
            if (ocb?.checked && oin) {
              currentRows.push({
                amount: oin.value,
                outstanding: other.dataset.outstanding ?? '0',
              });
            }
          }
          const currentSummary = summariseAllocations(multiLine.amount, currentRows);
          amount.value = suggestAllocation(candidate.outstanding, currentSummary.remainingOre);
        }
        updateMultiTally();
        if (cb.checked) amount.focus();
      });

      amount.addEventListener('input', () => updateMultiTally());

      row.append(cb, info, amount);
      multiListEl.append(row);
    }
    updateMultiTally();
  }

  async function openMultiMatchDialog(line: BankLine): Promise<void> {
    multiLine = line;
    multiCustomerCandidates = [];
    multiSupplierCandidates = [];
    el('#multi-match-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    el<HTMLInputElement>('#multi-match-desc').value = '';
    setStatus(multiStatus, '');
    multiListEl.replaceChildren();
    show(multiModeWrap, false);
    show(el('#multi-match-empty'), false);
    show(el('#multi-match-tally'), false);
    show(el('#multi-match-desc-wrap'), false);
    show(el('#multi-match-loading'), true);
    multiSubmitBtn.disabled = true;
    multiDialog.showModal();

    try {
      if (line.direction === 'inn') {
        const [fakturaer, supplierRes] = await Promise.all([
          listFaktura(ctx.company.id, {
            status: 'utstedt',
            document_type: 'faktura',
            exclude_credited: true,
            limit: 500,
          }),
          listSupplierInvoices(ctx.company.id, 'alle'),
        ]);
        multiCustomerCandidates = fakturaer
          .filter(
            (doc: Faktura) =>
              doc.status === 'utstedt' &&
              doc.document_type === 'faktura' &&
              (doc.payment_state === 'ubetalt' || doc.payment_state === 'delvis_betalt') &&
              (toOre(doc.outstanding ?? '0') ?? 0) > 0,
          )
          .map((doc: Faktura) => ({
            id: doc.id,
            label: t(
              `Faktura ${doc.document_number ?? doc.id} – ${doc.buyer_name}`,
              `Invoice ${doc.document_number ?? doc.id} – ${doc.buyer_name}`,
            ),
            meta: t(
              `Utestående ${kroner(doc.outstanding ?? doc.gross_total)}${doc.due_date ? ` · forfall ${isoDate(doc.due_date)}` : ''}`,
              `Outstanding ${kroner(doc.outstanding ?? doc.gross_total)}${doc.due_date ? ` · due ${isoDate(doc.due_date)}` : ''}`,
            ),
            outstanding: doc.outstanding ?? doc.gross_total,
          }));
        multiSupplierCandidates = supplierRes.items
          .filter(
            (inv: SupplierInvoice) =>
              inv.is_credit_note &&
              inv.payment_state !== 'betalt' &&
              inv.payment_state !== 'reversert' &&
              (toOre(inv.outstanding) ?? 0) > 0,
          )
          .map((inv: SupplierInvoice) => ({
            id: inv.id,
            label: t(
              `Kreditnota ${inv.invoice_number} – ${inv.supplier_name}`,
              `Credit note ${inv.invoice_number} – ${inv.supplier_name}`,
            ),
            meta: t(
              `Utestående ${kroner(inv.outstanding)} · dato ${isoDate(inv.invoice_date)}`,
              `Outstanding ${kroner(inv.outstanding)} · date ${isoDate(inv.invoice_date)}`,
            ),
            outstanding: inv.outstanding,
          }));
        multiModeSelect.value = 'customer';
        show(multiModeWrap, multiSupplierCandidates.length > 0);
      } else {
        const supplierRes = await listSupplierInvoices(ctx.company.id, 'alle');
        multiSupplierCandidates = supplierRes.items
          .filter(
            (inv: SupplierInvoice) =>
              !inv.is_credit_note &&
              inv.payment_state !== 'betalt' &&
              inv.payment_state !== 'reversert' &&
              (toOre(inv.outstanding) ?? 0) > 0,
          )
          .map((inv: SupplierInvoice) => ({
            id: inv.id,
            label: t(
              `Leverandørfaktura ${inv.invoice_number} – ${inv.supplier_name}`,
              `Supplier invoice ${inv.invoice_number} – ${inv.supplier_name}`,
            ),
            meta: t(
              `Utestående ${kroner(inv.outstanding)} · forfall ${isoDate(inv.due_date)}`,
              `Outstanding ${kroner(inv.outstanding)} · due ${isoDate(inv.due_date)}`,
            ),
            outstanding: inv.outstanding,
          }));
      }
      renderMultiCandidates();
    } catch (error: unknown) {
      setStatus(
        multiStatus,
        message(error, t('Vi fikk ikke hentet åpne fakturaer.', 'Could not load open invoices.')),
      );
    } finally {
      show(el('#multi-match-loading'), false);
    }
  }

  multiModeSelect.addEventListener('change', () => renderMultiCandidates());
  el('#multi-match-close').addEventListener('click', () => multiDialog.close());
  el('#multi-match-cancel').addEventListener('click', () => multiDialog.close());

  multiSubmitBtn.addEventListener('click', () => {
    if (multiLine === null) return;
    const mode = activeMultiMode();
    const chosen: { id: number; amount: string }[] = [];
    for (const row of multiListEl.querySelectorAll<HTMLElement>('.alloc-row')) {
      const cb = row.querySelector<HTMLInputElement>('input[type="checkbox"]');
      const input = row.querySelector<HTMLInputElement>('input.alloc-amount');
      if (!cb?.checked || !input) continue;
      const ore = toOre(input.value);
      if (ore === null || ore <= 0) return;
      chosen.push({ id: Number(row.dataset.id), amount: fromOre(ore) });
    }
    if (chosen.length === 0) return;

    const desc = el<HTMLInputElement>('#multi-match-desc').value.trim() || null;
    const payload =
      mode === 'customer'
        ? {
            allocations: chosen.map((c) => ({ document_id: c.id, amount: c.amount })),
            description: desc,
          }
        : {
            supplier_allocations: chosen.map((c) => ({
              supplier_invoice_id: c.id,
              amount: c.amount,
            })),
            description: desc,
          };

    multiSubmitBtn.disabled = true;
    setStatus(multiStatus, '');
    settleMultipleInvoicesFromBankLine(ctx.company.id, multiLine.id, payload)
      .then(async () => {
        multiDialog.close();
        setStatus(
          ctx.linesStatus,
          t(
            'Fordelingen ble bokført som ett samlet betalingsbilag.',
            'The allocation was posted as a single combined payment voucher.',
          ),
          'ok',
        );
        await ctx.actions.refreshSubledgers().catch(() => undefined);
        await ctx.actions.refreshLines();
      })
      .catch((error: unknown) => {
        multiSubmitBtn.disabled = false;
        setStatus(
          multiStatus,
          message(error, t('Vi fikk ikke bokført fordelingen.', 'Could not post the allocation.')),
        );
      });
  });

  return { openMultiMatchDialog };
}
