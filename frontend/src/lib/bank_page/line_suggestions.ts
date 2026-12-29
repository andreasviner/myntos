import {
  applyBankRuleToLine,
  confirmBankMatch,
  createFromBankLine,
  settleInvoiceFromBankLine,
  settleSupplierInvoiceFromBankLine,
  type BankLine,
  type SubledgerSuggestion,
} from '../api';
import { bookPsd2PaymentInstruction } from '../api_bank_payments';
import { fromOre, toOre } from '../bank-rules';
import { setStatus } from '../dom';
import { formatExchangeRateValue, isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import {
  isLineMatched,
  lockLineAction,
  mayWrite,
  message,
  node,
  signed,
  unlockLineAction,
  type BankPageContext,
} from './state';

/** Hva KID-en på linjen sier om fakturaen den hører til, slik serveren leste det. */
export function invoiceNote(line: BankLine): string {
  const invoice = line.invoice;
  if (invoice === null) return '';
  const which = t(
    `KID-en hører til faktura ${invoice.document_number ?? ''} til ${invoice.buyer_name}.`,
    `The KID belongs to invoice ${invoice.document_number ?? ''} for ${invoice.buyer_name}.`,
  );
  if (isLineMatched(line)) return which;
  switch (invoice.payment_state) {
    case 'ubetalt':
      return `${which} ${t('Den er ikke betalt.', 'It is unpaid.')}`;
    case 'delvis_betalt':
      return `${which} ${t(
        `Den er delvis betalt, og det står ${kroner(invoice.outstanding)} igjen.`,
        `It is partially paid, with ${kroner(invoice.outstanding)} remaining.`,
      )}`;
    case 'betalt':
      return `${which} ${t(
        'Den er betalt fra før. Er det denne innbetalingen, bekrefter du bilaget den ble ført på.',
        'It is already paid. If this is that payment, confirm the voucher it was posted to.',
      )}`;
    case 'kreditert':
      return `${which} ${t(
        'Den er kreditert, så kunden skylder ingenting på den.',
        'It has been credited, so the customer owes nothing on it.',
      )}`;
    case 'tapsfort':
      return `${which} ${t(
        'Den er tapsført som tap på fordring. Reverser tapsføringen dersom kunden likevel har betalt.',
        'It was written off as a bad debt. Reverse the write-off if the customer paid anyway.',
      )}`;
  }
}

export function suggestionList(
  ctx: BankPageContext,
  line: BankLine,
  items = line.suggestions,
): HTMLElement | null {
  if (items.length === 0) return null;
  const list = node('ul', undefined, 'suggestions');
  for (const suggestion of items) {
    const item = node('li', undefined, 'suggestion');
    item.dataset.confidence = suggestion.confidence;
    const body = node('div', undefined, 'suggestion-body');
    const title = node(
      'div',
      t(
        `${suggestion.confidence === 'sterk' ? 'Trolig' : 'Mulig'}: bilag ${suggestion.voucher_no}, ${isoDate(suggestion.occurred_on)}, ${suggestion.description}`,
        `${suggestion.confidence === 'sterk' ? 'Likely' : 'Possible'}: voucher ${suggestion.voucher_no}, ${isoDate(suggestion.occurred_on)}, ${suggestion.description}`,
      ),
      'suggestion-title',
    );
    body.append(
      title,
      node(
        'div',
        suggestion.reasons.map((r) => translateText(r)).join(' · '),
        'muted suggestion-reasons',
      ),
    );
    item.append(body);
    if (mayWrite(ctx)) {
      const confirm = node('button', t('Bekreft', 'Confirm'), 'btn btn-primary btn-tiny');
      confirm.type = 'button';
      confirm.addEventListener('click', () => {
        if (confirm.disabled || !lockLineAction(ctx, [line.id])) return;
        const companyId = ctx.company.id;
        confirm.disabled = true;
        confirm.textContent = t('Avstemmer …', 'Reconciling …');
        confirmBankMatch(companyId, line.id, suggestion.voucher_id)
          .then(() => {
            if (ctx.company?.id !== companyId) return;
            return ctx.actions.refreshLines();
          })
          .catch((error: unknown) => {
            if (ctx.company?.id !== companyId) return;
            confirm.disabled = false;
            confirm.textContent = t('Bekreft', 'Confirm');
            setStatus(
              ctx.linesStatus,
              message(error, t('Vi fikk ikke avstemt linjen.', 'Could not reconcile the line.')),
            );
          })
          .finally(() => {
            unlockLineAction(ctx, [line.id]);
          });
      });
      item.append(confirm);
    }
    list.append(item);
  }
  return list;
}

export function ruleSuggestionRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const suggestion = line.rule_suggestion;
  if (suggestion === null) return null;
  const box = node('div', undefined, 'rule-proposal');
  const info = node('div', undefined, 'suggestion-body');
  const head = node('div');
  head.append(
    node('span', t('Regelforslag', 'Rule suggestion'), 'rule-badge'),
    node('strong', suggestion.rule_name),
    document.createTextNode(` · ${translateText(suggestion.type_label)}`),
  );
  const details = [t(`«${suggestion.description}»`, `"${suggestion.description}"`)];
  if (suggestion.tax_code) {
    details.push(t(`mva-kode ${suggestion.tax_code}`, `VAT code ${suggestion.tax_code}`));
  }
  if (suggestion.party_name) details.push(suggestion.party_name);
  info.append(head, node('div', details.join(' · '), 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const apply = node(
      'button',
      t('Bokfør forslag', 'Post suggestion'),
      'btn btn-primary btn-tiny',
    );
    apply.type = 'button';
    apply.addEventListener('click', () => {
      if (apply.disabled || !mayWrite(ctx)) return;
      const confirmed = window.confirm(
        t(
          `Bokføre ${signed(line)} fra ${isoDate(line.booking_date)} etter regelen «${suggestion.rule_name}»?\n\n` +
            `Kategori: ${suggestion.type_label}\n` +
            `Beskrivelse: ${suggestion.description}\n\n` +
            'Det føres et bilag på bankens dato og beløp, og linjen blir avstemt mot det.',
          `Post ${signed(line)} from ${isoDate(line.booking_date)} using rule "${suggestion.rule_name}"?\n\n` +
            `Category: ${translateText(suggestion.type_label)}\n` +
            `Description: ${suggestion.description}\n\n` +
            'A voucher will be posted with the bank date and amount, and the line will be reconciled against it.',
        ),
      );
      if (!confirmed || !lockLineAction(ctx, [line.id])) return;
      const companyId = ctx.company.id;
      apply.disabled = true;
      apply.textContent = t('Bokfører …', 'Posting …');
      applyBankRuleToLine(companyId, line.id, { rule_id: suggestion.rule_id })
        .then(() => {
          if (ctx.company?.id !== companyId) return;
          return ctx.actions.refreshLines();
        })
        .catch((error: unknown) => {
          if (ctx.company?.id !== companyId) return;
          apply.disabled = false;
          apply.textContent = t('Bokfør forslag', 'Post suggestion');
          setStatus(
            ctx.linesStatus,
            message(error, t('Vi fikk ikke bokført forslaget.', 'Could not post the suggestion.')),
          );
        })
        .finally(() => {
          unlockLineAction(ctx, [line.id]);
        });
    });
    box.append(apply);
  }
  return box;
}

export function invoiceSettle(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const invoice = line.invoice;
  if (invoice === null || line.direction !== 'inn' || !mayWrite(ctx)) return null;
  if (invoice.payment_state !== 'ubetalt' && invoice.payment_state !== 'delvis_betalt') {
    return null;
  }
  const row = node('div', undefined, 'match-strip');
  const number = invoice.document_number ?? '';
  const lineOre = toOre(line.amount);
  const openOre = toOre(invoice.outstanding);
  const isOverpaid = lineOre !== null && openOre !== null && lineOre > openOre;

  if (isOverpaid) {
    const excessText = kroner(fromOre(lineOre - openOre));
    const info = node(
      'div',
      `${invoiceNote(line)} ${t(
        `Innbetalingen er ${excessText} høyere enn utestående på fakturaen.`,
        `The payment exceeds the outstanding invoice balance by ${excessText}.`,
      )}`,
      'suggestion-body',
    );
    const overpayBtn = node(
      'button',
      t('Før betaling og overbetaling …', 'Post payment and overpayment …'),
      'btn btn-primary btn-tiny',
    );
    overpayBtn.type = 'button';
    overpayBtn.addEventListener('click', () => {
      void ctx.actions.openMultiMatchDialog(line, { preselectInvoiceId: invoice.document_id });
    });
    row.append(info, overpayBtn);
    return row;
  }

  const info = node('div', invoiceNote(line), 'suggestion-body');
  const settle = node(
    'button',
    t(
      `Før som innbetaling på faktura ${number}`,
      `Post as incoming payment for invoice ${number}`,
    ),
    'btn btn-primary btn-tiny',
  );
  settle.type = 'button';
  settle.addEventListener('click', () => {
    if (settle.disabled || !mayWrite(ctx)) return;
    const confirmed = window.confirm(
      t(
        `Føre ${kroner(line.amount)} fra ${isoDate(line.booking_date)} som innbetaling på faktura ` +
          `${number} til ${invoice.buyer_name}?\n\n` +
          'Det føres et bilag på datoen og beløpet fra banken, og linjen blir avstemt mot det. ' +
          'Er det feil, reverserer du bilaget.',
        `Post ${kroner(line.amount)} from ${isoDate(line.booking_date)} as an incoming payment for invoice ` +
          `${number} to ${invoice.buyer_name}?\n\n` +
          'A voucher will be posted with the bank date and amount, and the line will be reconciled against it. ' +
          'If this is wrong, you can reverse the voucher.',
      ),
    );
    if (!confirmed || !lockLineAction(ctx, [line.id])) return;
    const companyId = ctx.company.id;
    const defaultLabel = settle.textContent ?? '';
    settle.disabled = true;
    settle.textContent = t('Fører …', 'Posting …');
    settleInvoiceFromBankLine(companyId, line.id, invoice.document_id)
      .then(async () => {
        if (ctx.company?.id !== companyId) return;
        await ctx.actions.refreshSubledgers().catch(() => undefined);
        await ctx.actions.refreshLines();
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        settle.disabled = false;
        settle.textContent = defaultLabel;
        setStatus(
          ctx.linesStatus,
          message(
            error,
            t('Vi fikk ikke ført innbetalingen.', 'Could not post the incoming payment.'),
          ),
        );
      })
      .finally(() => {
        unlockLineAction(ctx, [line.id]);
      });
  });
  row.append(info, settle);
  return row;
}

export function supplierInvoiceSuggestionList(
  ctx: BankPageContext,
  line: BankLine,
  items = line.supplier_invoice_suggestions,
): HTMLElement | null {
  if (line.direction !== 'ut' || items.length === 0) return null;
  const list = node('ul', undefined, 'suggestions');
  for (const suggestion of items) {
    const item = node('li', undefined, 'suggestion');
    item.dataset.confidence = suggestion.confidence;
    const body = node('div', undefined, 'suggestion-body');
    const title = node(
      'div',
      t(
        `${suggestion.confidence === 'sterk' ? 'Trolig' : 'Mulig'} leverandørfaktura: nr. ${suggestion.invoice_number} fra ${suggestion.supplier_name}, forfall ${isoDate(suggestion.due_date)}, utestående ${kroner(suggestion.outstanding)}`,
        `${suggestion.confidence === 'sterk' ? 'Likely' : 'Possible'} supplier invoice: no. ${suggestion.invoice_number} from ${suggestion.supplier_name}, due ${isoDate(suggestion.due_date)}, outstanding ${kroner(suggestion.outstanding)}`,
      ),
      'suggestion-title',
    );
    body.append(
      title,
      node(
        'div',
        suggestion.reasons.map((r) => translateText(r)).join(' · '),
        'muted suggestion-reasons',
      ),
    );
    item.append(body);
    if (mayWrite(ctx)) {
      const settle = node(
        'button',
        t(
          `Før som betaling av leverandørfaktura ${suggestion.invoice_number}`,
          `Post as payment of supplier invoice ${suggestion.invoice_number}`,
        ),
        'btn btn-primary btn-tiny',
      );
      settle.type = 'button';
      settle.addEventListener('click', () => {
        if (settle.disabled || !mayWrite(ctx)) return;
        const confirmed = window.confirm(
          t(
            `Føre ${kroner(line.amount)} fra ${isoDate(line.booking_date)} som betaling av ` +
              `leverandørfaktura ${suggestion.invoice_number} fra ${suggestion.supplier_name}?\n\n` +
              'Det føres et betalingsbilag mot konto 2400 på datoen og beløpet fra banken, og ' +
              'linjen blir avstemt mot det. Er det feil, reverserer du bilaget.',
            `Post ${kroner(line.amount)} from ${isoDate(line.booking_date)} as payment of ` +
              `supplier invoice ${suggestion.invoice_number} from ${suggestion.supplier_name}?\n\n` +
              'A payment voucher will be posted against account 2400 with the bank date and amount, and ' +
              'the line will be reconciled against it. If this is wrong, you can reverse the voucher.',
          ),
        );
        if (!confirmed || !lockLineAction(ctx, [line.id])) return;
        const companyId = ctx.company.id;
        const defaultLabel = settle.textContent ?? '';
        settle.disabled = true;
        settle.textContent = t('Fører …', 'Posting …');
        settleSupplierInvoiceFromBankLine(companyId, line.id, suggestion.supplier_invoice_id)
          .then(async () => {
            if (ctx.company?.id !== companyId) return;
            await ctx.actions.refreshSubledgers().catch(() => undefined);
            await ctx.actions.refreshLines();
          })
          .catch((error: unknown) => {
            if (ctx.company?.id !== companyId) return;
            settle.disabled = false;
            settle.textContent = defaultLabel;
            setStatus(
              ctx.linesStatus,
              message(error, t('Vi fikk ikke ført betalingen.', 'Could not post the payment.')),
            );
          })
          .finally(() => {
            unlockLineAction(ctx, [line.id]);
          });
      });
      item.append(settle);
    }
    list.append(item);
  }
  return list;
}

/** 1-click open 1500/2400 (opening-balance / unlinked) subledger settlement strip (feedback #41). */
export function subledgerSuggestionList(
  ctx: BankPageContext,
  line: BankLine,
  items: readonly SubledgerSuggestion[] = line.subledger_suggestions ?? [],
): HTMLElement | null {
  if (items.length === 0) return null;
  const list = node('ul', undefined, 'suggestions');
  for (const suggestion of items) {
    const item = node('li', undefined, 'suggestion');
    item.dataset.confidence = suggestion.confidence;
    const isCustomer = suggestion.account_number === '1500';
    const body = node('div', undefined, 'suggestion-body');
    const title = node(
      'div',
      isCustomer
        ? t(
            `Åpen kundefordring (konto 1500): ${suggestion.party_name} · åpen saldo ${kroner(suggestion.open_balance)}`,
            `Open customer receivable (account 1500): ${suggestion.party_name} · open balance ${kroner(suggestion.open_balance)}`,
          )
        : t(
            `Åpen leverandørgjeld (konto 2400): ${suggestion.party_name} · åpen saldo ${kroner(suggestion.open_balance)}`,
            `Open supplier payable (account 2400): ${suggestion.party_name} · open balance ${kroner(suggestion.open_balance)}`,
          ),
      'suggestion-title',
    );
    body.append(
      title,
      node(
        'div',
        suggestion.reasons.map((r) => translateText(r)).join(' · '),
        'muted suggestion-reasons',
      ),
    );
    item.append(body);
    if (mayWrite(ctx)) {
      const btn = node(
        'button',
        isCustomer
          ? t('Før innbetaling (1500)', 'Post payment (1500)')
          : t('Før betaling (2400)', 'Post payment (2400)'),
        'btn btn-primary btn-tiny',
      );
      btn.type = 'button';
      btn.addEventListener('click', () => {
        if (btn.disabled || !mayWrite(ctx)) return;
        const desc = isCustomer
          ? t(
              `Innbetaling kundefordring, ${suggestion.party_name}`,
              `Customer receivable payment, ${suggestion.party_name}`,
            )
          : t(
              `Betaling leverandørgjeld, ${suggestion.party_name}`,
              `Supplier payable payment, ${suggestion.party_name}`,
            );
        const confirmed = window.confirm(
          isCustomer
            ? t(
                `Føre ${kroner(line.amount)} fra ${isoDate(line.booking_date)} mot åpen kundefordring (konto 1500) for ${suggestion.party_name}?\n\nBilaget føres uten mva (kode 0) og reduserer kundens åpne saldo i reskontroen.`,
                `Post ${kroner(line.amount)} from ${isoDate(line.booking_date)} against open receivable (account 1500) for ${suggestion.party_name}?\n\nPosted without VAT (code 0), reducing the customer's open subledger balance.`,
              )
            : t(
                `Føre ${kroner(line.amount)} fra ${isoDate(line.booking_date)} mot åpen leverandørgjeld (konto 2400) for ${suggestion.party_name}?\n\nBilaget føres uten mva (kode 0) og reduserer leverandørens åpne saldo i reskontroen.`,
                `Post ${kroner(line.amount)} from ${isoDate(line.booking_date)} against open payable (account 2400) for ${suggestion.party_name}?\n\nPosted without VAT (code 0), reducing the supplier's open subledger balance.`,
              ),
        );
        if (!confirmed || !lockLineAction(ctx, [line.id])) return;
        const companyId = ctx.company.id;
        const defaultLabel = btn.textContent ?? '';
        btn.disabled = true;
        btn.textContent = t('Fører …', 'Posting …');
        createFromBankLine(companyId, line.id, {
          type_code: suggestion.type_code,
          description: desc.slice(0, 255),
          tax_code: '0',
          party_id: suggestion.party_id,
        })
          .then(async () => {
            if (ctx.company?.id !== companyId) return;
            await ctx.actions.refreshSubledgers().catch(() => undefined);
            await ctx.actions.refreshLines();
          })
          .catch((error: unknown) => {
            if (ctx.company?.id !== companyId) return;
            btn.disabled = false;
            btn.textContent = defaultLabel;
            setStatus(
              ctx.linesStatus,
              message(error, t('Vi fikk ikke ført oppgjøret.', 'Could not post the settlement.')),
            );
          })
          .finally(() => {
            unlockLineAction(ctx, [line.id]);
          });
      });
      item.append(btn);
    }
    list.append(item);
  }
  return list;
}

export function psd2BookingRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const p = line.psd2_payment;
  if (!p || !p.can_book || !mayWrite(ctx)) return null;
  const bar = node('div', undefined, 'psd2-book-bar');
  const info = node('div', undefined, 'suggestion-body');
  const head = node(
    'strong',
    t(
      `Fullført PSD2-betaling til ${p.creditor_name}`,
      `Completed PSD2 payment to ${p.creditor_name}`,
    ),
  );
  const details: string[] = [];
  if (p.currency !== 'NOK') {
    details.push(`${p.currency} ${p.amount}`);
    if (p.cost_amount) {
      const ccy = p.cost_currency || 'NOK';
      const costText = ccy === 'NOK' ? kroner(p.cost_amount) : `${ccy} ${p.cost_amount}`;
      details.push(t(`Belastet ${costText}`, `Debited ${costText}`));
    }
    if (p.exchange_rate) {
      const rateText = formatExchangeRateValue(p.exchange_rate);
      details.push(t(`Kurs ${rateText}`, `Rate ${rateText}`));
    }
  } else {
    details.push(kroner(p.amount));
  }
  if (p.supplier_invoice_id !== null) details.push(t('Leverandørfaktura', 'Supplier invoice'));
  else if (p.mva_filing_id !== null) details.push(t('MVA-oppgjør', 'VAT settlement'));
  else if (p.payroll_run_id !== null || p.kind === 'payroll') {
    details.push(t('Lønnsutbetaling', 'Payroll payment'));
  }
  info.append(head, node('div', details.join(' · '), 'muted psd2-book-meta'));

  const btn = node(
    'button',
    t('Bokfør PSD2-betaling', 'Post PSD2 payment'),
    'btn btn-primary btn-tiny',
  );
  btn.type = 'button';
  btn.addEventListener('click', async () => {
    if (btn.disabled || !lockLineAction(ctx, [line.id])) return;
    btn.disabled = true;
    btn.textContent = t('Bokfører …', 'Posting …');
    setStatus(ctx.linesStatus, '');
    try {
      const res = await bookPsd2PaymentInstruction(ctx.company.id, p.instruction_id, {
        paid_on: line.booking_date,
      });
      setStatus(
        ctx.linesStatus,
        t(
          `Bokførte PSD2-betalingen som bilag ${res.voucher_no}.`,
          `Posted the PSD2 payment as voucher ${res.voucher_no}.`,
        ),
        'ok',
      );
      if (p.supplier_invoice_id !== null) {
        await ctx.actions.refreshSubledgers().catch(() => undefined);
      }
      await ctx.actions.refreshLines({ preserveStatus: true });
    } catch (error: unknown) {
      btn.disabled = false;
      btn.textContent = t('Bokfør PSD2-betaling', 'Post PSD2 payment');
      setStatus(
        ctx.linesStatus,
        message(
          error,
          t('Vi fikk ikke bokført PSD2-betalingen.', 'Could not post the PSD2 payment.'),
        ),
      );
    } finally {
      unlockLineAction(ctx, [line.id]);
    }
  });

  bar.append(info, btn);
  return bar;
}
