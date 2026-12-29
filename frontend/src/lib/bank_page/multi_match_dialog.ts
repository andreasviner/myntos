import {
  listFaktura,
  listSupplierInvoices,
  settleMultipleInvoicesFromBankLine,
  type BankLine,
  type Faktura,
  type SupplierInvoice,
} from '../api';
import {
  fromOre,
  isEligibleOverpaymentAccount,
  suggestAllocation,
  summariseAllocations,
  toInputAmount,
  toOre,
} from '../bank-rules';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  describe,
  lockLineAction,
  mayWrite,
  message,
  node,
  signed,
  signedFromDecimal,
  unlockLineAction,
  type BankPageContext,
} from './state';

interface MultiMatchCandidate {
  id: number;
  label: string;
  meta: string;
  outstanding: string;
}

export interface MultiMatchDialogOptions {
  preselectInvoiceId?: number;
}

export interface MultiMatchDialogController {
  openMultiMatchDialog(line: BankLine, options?: MultiMatchDialogOptions): Promise<void>;
}

const DEFAULT_OVERPAY_ACCOUNT = '2900';

export function createMultiMatchDialog(ctx: BankPageContext): MultiMatchDialogController {
  const multiDialog = el<HTMLDialogElement>('#multi-match-dialog');
  const multiListEl = el<HTMLDivElement>('#multi-match-list');
  const multiModeWrap = el<HTMLDivElement>('#multi-match-mode-wrap');
  const multiModeSelect = el<HTMLSelectElement>('#multi-match-mode');
  const multiOverpayWrap = el<HTMLDivElement>('#multi-match-overpay-wrap');
  const multiOverpayCheck = el<HTMLInputElement>('#multi-match-overpay-check');
  const multiOverpayLabel = el<HTMLSpanElement>('#multi-match-overpay-label');
  const multiOverpayAccountWrap = el<HTMLDivElement>('#multi-match-overpay-account-wrap');
  const multiOverpayAccountSelect = el<HTMLSelectElement>('#multi-match-overpay-account');
  const multiStatus = el<HTMLParagraphElement>('#multi-match-status');
  const multiSubmitBtn = el<HTMLButtonElement>('#multi-match-submit');

  let multiLine: BankLine | null = null;
  let multiCustomerCandidates: MultiMatchCandidate[] = [];
  let multiSupplierCandidates: MultiMatchCandidate[] = [];
  let multiMatchSeq = 0;

  function activeMultiMode(): 'customer' | 'supplier' {
    if (multiLine?.direction === 'ut') return 'supplier';
    return multiModeSelect.value === 'supplier' ? 'supplier' : 'customer';
  }

  function activeMultiCandidates(): MultiMatchCandidate[] {
    return activeMultiMode() === 'customer' ? multiCustomerCandidates : multiSupplierCandidates;
  }

  function populateOverpayAccounts(): void {
    const prev = multiOverpayAccountSelect.value || DEFAULT_OVERPAY_ACCOUNT;
    multiOverpayAccountSelect.replaceChildren();
    const recommended: { number: string; label: string }[] = [
      {
        number: '2900',
        label: t(
          'Skylder kunden (2900 Forskudd fra kunder)',
          'Owed to customer (2900 Customer advances)',
        ),
      },
      {
        number: '7740',
        label: t('Øreavrunding (7740)', 'Rounding difference (7740)'),
      },
      {
        number: '3900',
        label: t('Annen driftsinntekt (3900)', 'Other operating income (3900)'),
      },
      {
        number: '8079',
        label: t('Annen finansinntekt (8079)', 'Other financial income (8079)'),
      },
    ];
    const recNumbers = new Set(recommended.map((item) => item.number));
    for (const item of recommended) {
      const opt = node('option', item.label);
      opt.value = item.number;
      multiOverpayAccountSelect.append(opt);
    }

    const bankGlNumbers = new Set(
      (ctx.company.bank_accounts ?? [])
        .map((acc) => acc.ledger_account_number)
        .filter((num): num is string => Boolean(num)),
    );
    const extras = (ctx.catalogue?.accounts ?? []).filter(
      (acc) =>
        !recNumbers.has(acc.number) && isEligibleOverpaymentAccount(acc.number, bankGlNumbers),
    );
    if (extras.length > 0) {
      const group = node('optgroup');
      group.label = t('Andre kontoer i kontoplanen', 'Other accounts in chart of accounts');
      for (const acc of extras) {
        const opt = node('option', `${acc.number} ${acc.description}`);
        opt.value = acc.number;
        group.append(opt);
      }
      multiOverpayAccountSelect.append(group);
    }

    if (
      prev &&
      Array.from(multiOverpayAccountSelect.options).some((opt) => opt.value === prev)
    ) {
      multiOverpayAccountSelect.value = prev;
    } else {
      multiOverpayAccountSelect.value = DEFAULT_OVERPAY_ACCOUNT;
    }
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
    const baseSummary = summariseAllocations(multiLine.amount, selectedRows);
    const canOverpay = activeMultiMode() === 'customer' && baseSummary.canBookOverpayment;
    if (!canOverpay) {
      multiOverpayCheck.checked = false;
    }
    show(multiOverpayWrap, canOverpay);
    if (canOverpay) {
      multiOverpayLabel.textContent = t(
        `Kunden betalte ${kroner(baseSummary.remainingDecimal)} for mye – bokfør restbeløpet på egen konto`,
        `Customer overpaid by ${kroner(baseSummary.remainingDecimal)} – post the remainder to a separate account`,
      );
    }
    show(multiOverpayAccountWrap, canOverpay && multiOverpayCheck.checked);

    const summary = summariseAllocations(multiLine.amount, selectedRows, {
      allowOverpayment: canOverpay && multiOverpayCheck.checked,
    });
    el('#multi-target').textContent = kroner(multiLine.amount);
    el('#multi-allocated').textContent = kroner(summary.allocatedDecimal);
    const remEl = el('#multi-remaining');
    remEl.textContent = signedFromDecimal(summary.remainingDecimal);
    remEl.classList.toggle('tally-ok', summary.canSubmit);
    remEl.classList.toggle('tally-err', !summary.canSubmit && selectedRows.length > 0);
    multiSubmitBtn.disabled = !summary.canSubmit;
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

  function renderMultiCandidates(preselectInvoiceId?: number): void {
    const candidates = activeMultiCandidates();
    multiListEl.replaceChildren();
    const emptyEl = el<HTMLParagraphElement>('#multi-match-empty');
    multiOverpayCheck.checked = false;
    show(multiOverpayWrap, false);
    show(multiOverpayAccountWrap, false);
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

    let preselectedRow: HTMLElement | null = null;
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
      amount.setAttribute(
        'aria-label',
        t(`Beløp for ${candidate.label}`, `Amount for ${candidate.label}`),
      );
      amount.disabled = true;

      if (
        preselectInvoiceId !== undefined &&
        activeMultiMode() === 'customer' &&
        candidate.id === preselectInvoiceId
      ) {
        cb.checked = true;
        amount.disabled = false;
        const openOre = toOre(candidate.outstanding);
        amount.value = openOre !== null && openOre > 0 ? toInputAmount(openOre) : '';
        preselectedRow = row;
      }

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

    if (preselectedRow !== null && multiLine !== null) {
      const openVal = preselectedRow.dataset.outstanding ?? '0';
      const preSummary = summariseAllocations(multiLine.amount, [
        { amount: openVal, outstanding: openVal },
      ]);
      if (activeMultiMode() === 'customer' && preSummary.canBookOverpayment) {
        multiOverpayCheck.checked = true;
        multiOverpayAccountSelect.value = DEFAULT_OVERPAY_ACCOUNT;
      }
    }
    updateMultiTally();
  }

  async function openMultiMatchDialog(
    line: BankLine,
    options?: MultiMatchDialogOptions,
  ): Promise<void> {
    if (!ctx.company || !mayWrite(ctx)) return;
    const companyId = ctx.company.id;
    const seq = ++multiMatchSeq;
    multiLine = line;
    multiCustomerCandidates = [];
    multiSupplierCandidates = [];
    populateOverpayAccounts();
    multiOverpayCheck.checked = false;
    el('#multi-match-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    el<HTMLInputElement>('#multi-match-desc').value = '';
    setStatus(multiStatus, '');
    multiListEl.replaceChildren();
    show(multiModeWrap, false);
    show(el('#multi-match-empty'), false);
    show(el('#multi-match-tally'), false);
    show(multiOverpayWrap, false);
    show(multiOverpayAccountWrap, false);
    show(el('#multi-match-desc-wrap'), false);
    show(el('#multi-match-loading'), true);
    multiSubmitBtn.disabled = true;
    if (!multiDialog.open) multiDialog.showModal();

    try {
      if (line.direction === 'inn') {
        const [fakturaer, supplierRes] = await Promise.all([
          listFaktura(companyId, {
            status: 'utstedt',
            document_type: 'faktura',
            exclude_credited: true,
            limit: 500,
          }),
          listSupplierInvoices(companyId, 'alle'),
        ]);
        if (seq !== multiMatchSeq || ctx.company?.id !== companyId || !multiDialog.open) return;
        multiCustomerCandidates = fakturaer
          .filter(
            (doc: Faktura) =>
              doc.status === 'utstedt' &&
              doc.document_type === 'faktura' &&
              (doc.currency_code ?? 'NOK').toUpperCase() === 'NOK' &&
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
              (inv.currency ?? 'NOK').toUpperCase() === 'NOK' &&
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
        const supplierRes = await listSupplierInvoices(companyId, 'alle');
        if (seq !== multiMatchSeq || ctx.company?.id !== companyId || !multiDialog.open) return;
        multiSupplierCandidates = supplierRes.items
          .filter(
            (inv: SupplierInvoice) =>
              !inv.is_credit_note &&
              (inv.currency ?? 'NOK').toUpperCase() === 'NOK' &&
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
      renderMultiCandidates(options?.preselectInvoiceId);
    } catch (error: unknown) {
      if (seq !== multiMatchSeq || ctx.company?.id !== companyId || !multiDialog.open) return;
      setStatus(
        multiStatus,
        message(error, t('Vi fikk ikke hentet åpne fakturaer.', 'Could not load open invoices.')),
      );
    } finally {
      if (seq === multiMatchSeq) {
        show(el('#multi-match-loading'), false);
      }
    }
  }

  multiModeSelect.addEventListener('change', () => renderMultiCandidates());
  multiOverpayCheck.addEventListener('change', () => updateMultiTally());
  el('#multi-match-close').addEventListener('click', () => multiDialog.close());
  el('#multi-match-cancel').addEventListener('click', () => multiDialog.close());
  multiDialog.addEventListener('close', () => {
    multiMatchSeq += 1;
    multiLine = null;
    show(el('#multi-match-loading'), false);
  });

  multiSubmitBtn.addEventListener('click', () => {
    if (multiLine === null || multiSubmitBtn.disabled) return;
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
    const lineId = multiLine.id;
    const companyId = ctx.company.id;
    const submitSeq = multiMatchSeq;
    if (!lockLineAction(ctx, [lineId])) return;

    const desc = el<HTMLInputElement>('#multi-match-desc').value.trim() || null;
    const includeOverpayment =
      mode === 'customer' && !multiOverpayWrap.hidden && multiOverpayCheck.checked;
    const payload =
      mode === 'customer'
        ? {
            allocations: chosen.map((c) => ({ document_id: c.id, amount: c.amount })),
            description: desc,
            ...(includeOverpayment
              ? {
                  allow_overpayment: true,
                  overpayment_account_number:
                    multiOverpayAccountSelect.value || DEFAULT_OVERPAY_ACCOUNT,
                }
              : {}),
          }
        : {
            supplier_allocations: chosen.map((c) => ({
              supplier_invoice_id: c.id,
              amount: c.amount,
            })),
            description: desc,
          };

    multiSubmitBtn.disabled = true;
    multiSubmitBtn.textContent = t('Bokfører …', 'Posting …');
    setStatus(multiStatus, '');
    settleMultipleInvoicesFromBankLine(companyId, lineId, payload)
      .then(async () => {
        if (ctx.company?.id !== companyId) return;
        if (submitSeq === multiMatchSeq && multiDialog.open) {
          multiDialog.close();
        }
        setStatus(
          ctx.linesStatus,
          includeOverpayment
            ? t(
                'Innbetaling og overbetaling ble bokført som ett samlet betalingsbilag.',
                'Payment and overpayment were posted as a single combined payment voucher.',
              )
            : t(
                'Fordelingen ble bokført som ett samlet betalingsbilag.',
                'The allocation was posted as a single combined payment voucher.',
              ),
          'ok',
        );
        await ctx.actions.refreshSubledgers().catch(() => undefined);
        await ctx.actions.refreshLines({ preserveStatus: true });
      })
      .catch((error: unknown) => {
        if (submitSeq !== multiMatchSeq || ctx.company?.id !== companyId || !multiDialog.open) {
          return;
        }
        updateMultiTally();
        setStatus(
          multiStatus,
          message(error, t('Vi fikk ikke bokført fordelingen.', 'Could not post the allocation.')),
        );
      })
      .finally(() => {
        if (submitSeq === multiMatchSeq) {
          multiSubmitBtn.textContent = t('Bokfør fordeling', 'Post allocation');
        }
        unlockLineAction(ctx, [lineId]);
      });
  });

  return { openMultiMatchDialog };
}
