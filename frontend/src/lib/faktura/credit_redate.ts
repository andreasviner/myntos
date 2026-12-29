/**
 * Full/partial credit note issuance and invoice redating with live legal preview.
 */
import {
  ApiError,
  changeFakturaDate,
  creditFaktura,
  previewChangeFakturaDate,
  type Faktura,
  type LinePayload,
} from '../api';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, formatPriceInput, isoDate, todayIso } from '../format';
import { t } from '../i18n';
import { parseInvoiceLines } from '../produkter';
import { computeInvoiceTotalsExact } from './decimal_math';
import { fillDefinitionList, focusLineField, value } from './dom';
import { addIsoDays, decimalSign, diffIsoDays, formatMoney } from './labels';
import { catalogueRatePercentString } from './lines';
import type { FakturaContext } from './state';

export function closeCredit(ctx: FakturaContext): void {
  ctx.state.crediting = null;
  show(ctx.dom.creditCard, false);
  ctx.actions.syncOpenRowState();
}

export function willSendCreditEhf(ctx: FakturaContext, item: Faktura): boolean {
  return (
    ctx.state.mayWrite &&
    ctx.state.peppol?.can_send === true &&
    item.buyer_orgnr !== null &&
    item.ehf_sending !== null &&
    item.ehf_sending.status !== 'failed'
  );
}

export function addCreditLineRow(ctx: FakturaContext, line: {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_code: string;
  tax_rate_percent?: string;
  discount_percent: string;
  income_account_number?: string;
}): void {
  const tr = document.createElement('tr');
  tr.dataset.unitCode = line.unit_code;
  tr.dataset.taxCode = line.tax_code;
  if (line.tax_rate_percent !== undefined && line.tax_rate_percent !== '') {
    tr.dataset.taxRatePercent = line.tax_rate_percent;
  }
  if (line.income_account_number) tr.dataset.incomeAccount = line.income_account_number;

  const descInput = document.createElement('input');
  descInput.type = 'text';
  descInput.name = 'description';
  descInput.value = line.description;
  descInput.maxLength = 500;
  descInput.required = true;

  const qtyInput = document.createElement('input');
  qtyInput.type = 'text';
  qtyInput.inputMode = 'decimal';
  qtyInput.name = 'quantity';
  qtyInput.value = formatDecimalInput(line.quantity);

  const priceInput = document.createElement('input');
  priceInput.type = 'text';
  priceInput.inputMode = 'decimal';
  priceInput.name = 'unit_price';
  priceInput.value = formatPriceInput(line.unit_price);

  const taxOpt = ctx.state.catalogue.tax_options.find((o) => o.tax_code === line.tax_code);
  const taxCell = document.createElement('td');
  taxCell.textContent = taxOpt ? `${formatDecimalInput(taxOpt.rate_percent)} %` : line.tax_code;

  const discInput = document.createElement('input');
  discInput.type = 'text';
  discInput.inputMode = 'decimal';
  discInput.name = 'discount_percent';
  discInput.value = formatDecimalInput(line.discount_percent);

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn-link';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.addEventListener('click', () => {
    tr.remove();
    updateCreditPartialPreview(ctx);
  });

  for (const input of [qtyInput, priceInput, discInput]) {
    input.addEventListener('input', () => updateCreditPartialPreview(ctx));
  }

  const tdDesc = document.createElement('td');
  tdDesc.append(descInput);
  const tdQty = document.createElement('td');
  tdQty.append(qtyInput);
  const tdPrice = document.createElement('td');
  tdPrice.append(priceInput);
  const tdDisc = document.createElement('td');
  tdDisc.append(discInput);
  const tdAct = document.createElement('td');
  tdAct.append(removeBtn);

  tr.append(tdDesc, tdQty, tdPrice, taxCell, tdDisc, tdAct);
  ctx.dom.creditLinesBody.append(tr);
}

export function readCreditLines(ctx: FakturaContext) {
  return parseInvoiceLines(
    [...ctx.dom.creditLinesBody.querySelectorAll<HTMLTableRowElement>('tr')].map((tr) => ({
      description: value(tr, 'description'),
      quantity: value(tr, 'quantity'),
      unit_price: value(tr, 'unit_price'),
      tax_code: tr.dataset.taxCode ?? ctx.actions.defaultTaxCode(),
      unit_code: tr.dataset.unitCode ?? ctx.state.catalogue.default_unit,
      discount_percent: value(tr, 'discount_percent'),
      income_account_number: tr.dataset.incomeAccount || null,
    })),
  );
}

export function updateCreditPartialPreview(ctx: FakturaContext): void {
  if (ctx.state.crediting === null) return;
  const currency = ctx.state.crediting.currency_code;
  const rows = [...ctx.dom.creditLinesBody.querySelectorAll<HTMLTableRowElement>('tr')];
  const totals = computeInvoiceTotalsExact({
    lines: rows.map((row) => ({
      quantity: value(row, 'quantity'),
      unitPrice: value(row, 'unit_price'),
      discountPercent: value(row, 'discount_percent'),
      ratePercent:
        row.dataset.taxRatePercent !== undefined && row.dataset.taxRatePercent !== ''
          ? row.dataset.taxRatePercent
          : catalogueRatePercentString(ctx, row.dataset.taxCode ?? ''),
    })),
    discountMode: 'none',
    discountValueRaw: '',
    reverseCharge: ctx.state.crediting.reverse_charge,
  });
  const remainingRaw = ctx.state.crediting.remaining_creditable ?? ctx.state.crediting.gross_total;
  const estStr = formatMoney(totals.gross, currency);
  const remStr = formatMoney(remainingRaw, currency);
  ctx.dom.creditPartialPreview.textContent = t(
    `Beregnet delkreditnota inkl. mva: ${estStr} (gjenstående krediterbart: ${remStr}).`,
    `Estimated partial credit note incl. VAT: ${estStr} (remaining creditable: ${remStr}).`,
  );
}

export function syncCreditModeUI(ctx: FakturaContext): void {
  show(ctx.dom.creditPartialBox, ctx.dom.creditModePartial.checked);
  ctx.dom.creditSubmit.textContent = ctx.dom.creditModePartial.checked
    ? t('Utsted delkreditnota', 'Issue partial credit note')
    : t('Utsted full kreditnota', 'Issue full credit note');
  if (ctx.dom.creditModePartial.checked) updateCreditPartialPreview(ctx);
}

export function openCredit(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  closeRedate(ctx);
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  ctx.state.crediting = item;
  setStatus(ctx.dom.creditStatus, '');
  el('#credit-title').textContent = t(
    `Kreditnota for faktura ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Credit note for invoice ${item.document_number ?? ''} to ${item.buyer_name}`,
  );

  const hasAlreadyCredited = decimalSign(item.credited_amount) > 0;
  const remaining = item.remaining_creditable ?? item.gross_total;
  const rows: [string, string, 'grand' | 'warn' | null][] = [
    [t('Opprinnelig fakturabeløp', 'Original invoice amount'), formatMoney(item.gross_total, item.currency_code), null],
    [t('Allerede kreditert', 'Already credited'), formatMoney(item.credited_amount ?? '0.00', item.currency_code), null],
    [t('Gjenstående krediterbart', 'Remaining creditable'), formatMoney(remaining, item.currency_code), 'grand'],
  ];
  fillDefinitionList(el<HTMLDListElement>('#credit-summary'), rows);

  ctx.dom.creditLinesBody.replaceChildren();
  for (const line of item.lines) addCreditLineRow(ctx, line);

  ctx.dom.creditModeFull.disabled = hasAlreadyCredited;
  if (hasAlreadyCredited) {
    ctx.dom.creditModePartial.checked = true;
  } else {
    ctx.dom.creditModeFull.checked = true;
  }
  ctx.dom.creditNoteInput.value = '';

  const sends = willSendCreditEhf(ctx, item);
  ctx.dom.creditEhfNotice.textContent = sends
    ? t(
        `Fakturaen ble sendt som EHF, så kreditnotaen sendes også som EHF til ${item.buyer_name} (${item.buyer_orgnr}) med en gang.`,
        `The invoice was sent as EHF, so the credit note will also be sent as EHF to ${item.buyer_name} (${item.buyer_orgnr}) immediately.`,
      )
    : '';
  show(ctx.dom.creditEhfNotice, sends);

  syncCreditModeUI(ctx);
  ctx.dom.creditSubmit.disabled = false;
  show(ctx.dom.creditCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.creditCard, wasCompact);
}

export function closeRedate(ctx: FakturaContext): void {
  ctx.state.redating = null;
  ctx.state.redatePreviewData = null;
  ctx.state.redatePreviewSeq += 1;
  show(ctx.dom.redateCard, false);
  ctx.actions.syncOpenRowState();
}

export function renderRedateFindings(_ctx: FakturaContext, 
  list: HTMLUListElement,
  items: { rule: string; message: string }[],
): void {
  list.replaceChildren();
  for (const item of items) {
    const li = document.createElement('li');
    const rule = document.createElement('span');
    rule.className = 'rule';
    rule.textContent = item.rule;
    const text = document.createElement('span');
    text.textContent =
      item.message.length > 0
        ? item.message.charAt(0).toUpperCase() + item.message.slice(1)
        : item.message;
    li.append(rule, text);
    list.append(li);
  }
  show(list, items.length > 0);
}

export function applyRedateTargetDate(ctx: FakturaContext, nextIssueIso: string): void {
  ctx.dom.redateIssueDateInput.value = nextIssueIso;
  if (!ctx.state.redateDueManual && nextIssueIso !== '') {
    ctx.dom.redateDueDateInput.value = addIsoDays(nextIssueIso, ctx.state.redateTermDays);
  }
  if (!ctx.state.redateDeliveryManual && ctx.state.redateDeliveryFollowedIssue && nextIssueIso !== '') {
    ctx.dom.redateDeliveryDateInput.value = nextIssueIso;
  }
  void refreshRedatePreview(ctx);
}

export async function refreshRedatePreview(ctx: FakturaContext): Promise<void> {
  const item = ctx.state.redating;
  if (item === null) return;
  const issueIso = ctx.dom.redateIssueDateInput.value.trim();
  if (issueIso === '') {
    ctx.state.redatePreviewData = null;
    show(ctx.dom.redatePreviewBox, false);
    show(ctx.dom.redateConsequence, false);
    show(ctx.dom.redateFindingsWrap, false);
    ctx.dom.redateSubmit.disabled = true;
    return;
  }
  const seq = ++ctx.state.redatePreviewSeq;
  ctx.dom.redateSubmit.disabled = true;
  setStatus(ctx.dom.redateStatus, t('Kontrollerer ny fakturadato …', 'Checking new invoice date …'), 'ok');
  try {
    const preview = await previewChangeFakturaDate(ctx.state.company.id, item.id, {
      issue_date: issueIso,
      due_date: ctx.dom.redateDueDateInput.value.trim() || null,
      delivery_date: ctx.dom.redateDeliveryDateInput.value.trim() || null,
    });
    if (seq !== ctx.state.redatePreviewSeq || ctx.state.redating?.id !== item.id) return;
    ctx.state.redatePreviewData = preview;
    setStatus(ctx.dom.redateStatus, '');

    const previewRows: [string, string, 'grand' | 'warn' | null][] = [
      [
        t('Kreditnota (bakgrunn)', 'Credit note (background)'),
        t(
          `${preview.next_credit_note_number} · datert ${isoDate(preview.credit_note_date)}`,
          `${preview.next_credit_note_number} · dated ${isoDate(preview.credit_note_date)}`,
        ),
        null,
      ],
      [
        t('Ny faktura', 'New invoice'),
        t(
          `${preview.next_invoice_number} · fakturadato ${isoDate(preview.new_issue_date)}` +
            (preview.new_due_date !== null ? `, forfall ${isoDate(preview.new_due_date)}` : ''),
          `${preview.next_invoice_number} · invoice date ${isoDate(preview.new_issue_date)}` +
            (preview.new_due_date !== null ? `, due ${isoDate(preview.new_due_date)}` : ''),
        ),
        'grand',
      ],
    ];
    if (preview.payments_to_transfer_count > 0) {
      const payLabel = formatMoney(preview.payments_to_transfer_amount, preview.currency_code);
      previewRows.push([
        t('Innbetalinger', 'Payments'),
        t(
          `${payLabel} overføres automatisk til ny faktura (bankkonto 1920 røres ikke)`,
          `${payLabel} is transferred automatically to the new invoice (bank account 1920 is untouched)`,
        ),
        null,
      ]);
    }
    fillDefinitionList(ctx.dom.redatePreviewSummary, previewRows);
    ctx.dom.redateConsequence.textContent = preview.was_sent_to_customer
      ? t(
          `Faktura ${preview.original_document_number} krediteres (${preview.next_credit_note_number}) og erstattes av ny faktura ${preview.next_invoice_number}.`,
          `Invoice ${preview.original_document_number} will be credited (${preview.next_credit_note_number}) and replaced by new invoice ${preview.next_invoice_number}.`,
        )
      : t(
          `Faktura ${preview.original_document_number} krediteres (${preview.next_credit_note_number}) og erstattes av ny faktura ${preview.next_invoice_number}. Har du ikke sendt originalen til kunden, trenger du bare å sende den nye fakturaen.`,
          `Invoice ${preview.original_document_number} will be credited (${preview.next_credit_note_number}) and replaced by new invoice ${preview.next_invoice_number}. If you have not sent the original to the customer, you only need to send the new invoice.`,
        );
    show(ctx.dom.redateConsequence, preview.can_proceed);
    renderRedateFindings(ctx, ctx.dom.redateBlockingList, preview.blocking);
    renderRedateFindings(ctx, ctx.dom.redateWarningsList, preview.warnings);
    show(ctx.dom.redateFindingsWrap, preview.blocking.length > 0 || preview.warnings.length > 0);
    show(ctx.dom.redatePreviewBox, true);
    ctx.dom.redateSubmit.disabled = !preview.can_proceed;
  } catch (error: unknown) {
    if (seq !== ctx.state.redatePreviewSeq || ctx.state.redating?.id !== item.id) return;
    ctx.state.redatePreviewData = null;
    show(ctx.dom.redatePreviewBox, false);
    show(ctx.dom.redateConsequence, false);
    show(ctx.dom.redateFindingsWrap, false);
    ctx.dom.redateSubmit.disabled = true;
    setStatus(
      ctx.dom.redateStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke kontrollere ny fakturadato.', 'Could not check the new invoice date.'),
    );
  }
}

export function openRedate(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  closeCredit(ctx);
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  ctx.state.redating = item;
  ctx.state.redatePreviewData = null;
  ctx.state.redateDueManual = false;
  ctx.state.redateDeliveryManual = false;
  setStatus(ctx.dom.redateStatus, '');
  el('#redate-title').textContent = t(
    `Endre fakturadato for faktura ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Change invoice date for invoice ${item.document_number ?? ''} to ${item.buyer_name}`,
  );

  const origIssue = item.issue_date ?? todayIso();
  const rawTerm =
    item.due_date !== null && item.issue_date !== null
      ? diffIsoDays(item.issue_date, item.due_date)
      : null;
  ctx.state.redateTermDays =
    rawTerm !== null && rawTerm >= 0 && rawTerm <= 365
      ? rawTerm
      : ctx.state.catalogue.default_payment_term_days;
  ctx.state.redateDeliveryFollowedIssue =
    item.delivery_date !== null && item.issue_date !== null && item.delivery_date === item.issue_date;

  const payText =
    item.payment_state === 'betalt'
      ? t(
          `Betalt (${formatMoney(item.paid_amount ?? item.gross_total, item.currency_code)})`,
          `Paid (${formatMoney(item.paid_amount ?? item.gross_total, item.currency_code)})`,
        )
      : item.payment_state === 'delvis_betalt'
        ? t(
            `Delvis betalt (${formatMoney(item.paid_amount ?? '0.00', item.currency_code)})`,
            `Partially paid (${formatMoney(item.paid_amount ?? '0.00', item.currency_code)})`,
          )
        : t('Ubetalt', 'Unpaid');
  fillDefinitionList(el<HTMLDListElement>('#redate-summary'), [
    [t('Gjeldende fakturadato', 'Current invoice date'), isoDate(origIssue), null],
    [
      t('Beløp inkl. mva', 'Amount incl. VAT'),
      formatMoney(item.gross_total, item.currency_code),
      null,
    ],
    [t('Betalingsstatus', 'Payment status'), payText, null],
  ]);

  // Pre-fill target issue date with delivery_date when the invoice was issued
  // later than delivery (the most common case when correcting a date), else
  // fall back to lawful § 5-1-3 previous month-end or original issue date.
  const suggestedDate =
    item.delivery_date !== null && item.delivery_date !== origIssue
      ? item.delivery_date
      : (ctx.state.catalogue.previous_month_end_lawful_date ?? origIssue);
  ctx.dom.redateIssueDateInput.value = suggestedDate;
  ctx.dom.redateDueDateInput.value = addIsoDays(suggestedDate, ctx.state.redateTermDays);
  ctx.dom.redateDeliveryDateInput.value =
    ctx.state.redateDeliveryFollowedIssue ? suggestedDate : (item.delivery_date ?? '');
  ctx.dom.redateNoteInput.value = '';
  ctx.dom.redateAdvanced.open = false;
  ctx.actions.syncPrevMonthShortcut(ctx.dom.redatePrevMonthBtn, (iso) => applyRedateTargetDate(ctx, iso));

  show(ctx.dom.redatePreviewBox, false);
  show(ctx.dom.redateConsequence, false);
  show(ctx.dom.redateFindingsWrap, false);
  ctx.dom.redateSubmit.disabled = true;
  show(ctx.dom.redateCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.redateCard, wasCompact);
  void refreshRedatePreview(ctx);
}

const creditInFlight = new WeakSet<FakturaContext>();
const redateInFlight = new WeakSet<FakturaContext>();

export function bindCreditRedateEvents(ctx: FakturaContext): void {
  ctx.dom.creditModeFull.addEventListener('change', () => syncCreditModeUI(ctx));

  ctx.dom.creditModePartial.addEventListener('change', () => syncCreditModeUI(ctx));

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-credit-close]')) {
    btn.addEventListener('click', () => closeCredit(ctx));
  }

  ctx.dom.creditForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (ctx.state.crediting === null || ctx.dom.creditSubmit.disabled || creditInFlight.has(ctx)) return;
    const item = ctx.state.crediting;
    const isPartial = ctx.dom.creditModePartial.checked;
    const noteText = ctx.dom.creditNoteInput.value.trim() || null;
    let linesPayload: LinePayload[] | null = null;
    if (isPartial) {
      const parsed = readCreditLines(ctx);
      if (!parsed.ok) {
        setStatus(ctx.dom.creditStatus, parsed.error.message);
        focusLineField(ctx.dom.creditLinesBody, 'tr', parsed.error.index, parsed.error.field);
        return;
      }
      if (parsed.lines.length === 0) {
        setStatus(
          ctx.dom.creditStatus,
          t(
            'Delkreditnotaen må ha minst en linje.',
            'The partial credit note must have at least one line.',
          ),
        );
        return;
      }
      linesPayload = parsed.lines;
    }

    creditInFlight.add(ctx);
    ctx.dom.creditSubmit.disabled = true;
    setStatus(ctx.dom.creditStatus, t('Utsteder kreditnota …', 'Issuing credit note …'), 'ok');
    void creditFaktura(ctx.state.company.id, item.id, {
      note: noteText,
      lines: linesPayload,
    })
      .then(async (note) => {
        creditInFlight.delete(ctx);
        if (ctx.state.crediting?.id === item.id) closeCredit(ctx);
        const issued = t(
          `Kreditnota ${note.document_number} (${formatMoney(note.gross_total, note.currency_code)}) er utstedt.`,
          `Credit note ${note.document_number} (${formatMoney(note.gross_total, note.currency_code)}) has been issued.`,
        );
        if (willSendCreditEhf(ctx, item)) {
          await ctx.actions.transmit(note, ctx.dom.pageStatus, `${issued} `);
          return;
        }
        await refreshAfterWrite(() => ctx.actions.refresh(), ctx.dom.pageStatus, issued);
      })
      .catch((error: unknown) => {
        creditInFlight.delete(ctx);
        if (ctx.state.crediting?.id === item.id) {
          setStatus(
            ctx.dom.creditStatus,
            error instanceof ApiError
              ? error.message
              : t('Krediteringen feilet.', 'Crediting failed.'),
          );
          ctx.dom.creditSubmit.disabled = false;
        }
      });
  });

  ctx.dom.redateIssueDateInput.addEventListener('change', () => {
    applyRedateTargetDate(ctx, ctx.dom.redateIssueDateInput.value.trim());
  });

  ctx.dom.redateDueDateInput.addEventListener('change', () => {
    ctx.state.redateDueManual = true;
    void refreshRedatePreview(ctx);
  });

  ctx.dom.redateDeliveryDateInput.addEventListener('change', () => {
    ctx.state.redateDeliveryManual = true;
    void refreshRedatePreview(ctx);
  });

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-redate-close]')) {
    btn.addEventListener('click', () => closeRedate(ctx));
  }

  ctx.dom.redateForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (ctx.state.redating === null || ctx.dom.redateSubmit.disabled || redateInFlight.has(ctx)) return;
    const item = ctx.state.redating;
    const issueIso = ctx.dom.redateIssueDateInput.value.trim();
    if (issueIso === '') {
      setStatus(ctx.dom.redateStatus, t('Velg en ny fakturadato.', 'Select a new invoice date.'));
      return;
    }
    if (ctx.state.redatePreviewData === null || !ctx.state.redatePreviewData.can_proceed) {
      setStatus(
        ctx.dom.redateStatus,
        t(
          'Løs blokkerende forhold før du endrer fakturadato.',
          'Resolve blocking issues before changing the invoice date.',
        ),
      );
      return;
    }
    redateInFlight.add(ctx);
    ctx.dom.redateSubmit.disabled = true;
    ctx.dom.redateSubmit.textContent = t('Endrer fakturadato …', 'Changing invoice date …');
    setStatus(
      ctx.dom.redateStatus,
      t(
        'Oppretter kreditnota og ny faktura i bakgrunnen …',
        'Creating credit note and new invoice in the background …',
      ),
      'ok',
    );
    void changeFakturaDate(ctx.state.company.id, item.id, {
      issue_date: issueIso,
      due_date: ctx.dom.redateDueDateInput.value.trim() || null,
      delivery_date: ctx.dom.redateDeliveryDateInput.value.trim() || null,
      note: ctx.dom.redateNoteInput.value.trim() || null,
    })
      .then(async (res) => {
        redateInFlight.delete(ctx);
        const stillSameRedate = ctx.state.redating?.id === item.id;
        if (stillSameRedate) closeRedate(ctx);
        const refreshed = await refreshSafely(() => ctx.actions.refresh());
        const freshRepl =
          ctx.state.documents.find((doc) => doc.id === res.replacement.id) ?? res.replacement;
        if (stillSameRedate) ctx.actions.openDetail(freshRepl);
        const parts: string[] = [
          t(
            `Fakturadato endret til ${isoDate(res.replacement.issue_date ?? issueIso)}.`,
            `Invoice date changed to ${isoDate(res.replacement.issue_date ?? issueIso)}.`,
          ),
          t(
            `Ny faktura ${res.replacement.document_number ?? ''} er klar, og tidligere faktura er kreditert i bakgrunnen.`,
            `New invoice ${res.replacement.document_number ?? ''} is ready, and the previous invoice has been credited in the background.`,
          ),
        ];
        if (res.payment_transfer_voucher_no !== null) {
          parts.push(
            t(
              `Innbetaling på ${formatMoney(res.transferred_payment_amount, res.replacement.currency_code)} er overført automatisk.`,
              `Payment of ${formatMoney(res.transferred_payment_amount, res.replacement.currency_code)} has been transferred automatically.`,
            ),
          );
        }
        if (res.was_sent_to_customer) {
          parts.push(
            t(
              'Husk å sende både kreditnotaen og den nye fakturaen til kunden siden originalfakturaen allerede var sendt.',
              'Remember to send both the credit note and the new invoice to the customer since the original invoice had already been sent.',
            ),
          );
        }
        const msg = parts.join(' ');
        if (stillSameRedate) {
          setStatus(ctx.dom.detailStatus, refreshed ? msg : refreshFailedNotice(msg), 'ok');
        }
      })
      .catch((error: unknown) => {
        redateInFlight.delete(ctx);
        if (ctx.state.redating?.id === item.id) {
          setStatus(
            ctx.dom.redateStatus,
            error instanceof ApiError
              ? error.message
              : t('Kunne ikke endre fakturadato.', 'Could not change the invoice date.'),
          );
          ctx.dom.redateSubmit.disabled = false;
        }
      })
      .finally(() => {
        ctx.dom.redateSubmit.textContent = t('Endre fakturadato', 'Change invoice date');
      });
  });
}
