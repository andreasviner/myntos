import {
  applyBankRuleToLine,
  applyBankRulesBatch,
  confirmBankMatch,
  listBankLines,
  removeBankMatch,
  settleInvoiceFromBankLine,
  settleSupplierInvoiceFromBankLine,
  type BankLine,
} from '../api';
import { bookPsd2PaymentInstruction } from '../api_bank_payments';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import { createActionControls } from './line_create_form';
import {
  LINES_PAGE_SIZE,
  activeLineFilterOptions,
  describe,
  hasActiveLineFilters,
  isLineMatched,
  mayWrite,
  message,
  node,
  signed,
  type BankPageContext,
} from './state';

export interface LinesController {
  refreshLines(append?: boolean): Promise<void>;
  rerenderLinesOnLangChange(): void;
  updateBatchRulesBar(): void;
  updateLinesPager(): void;
}

export function createLinesController(ctx: BankPageContext): LinesController {
  function matchedRow(line: BankLine): HTMLElement {
    const row = node('div', undefined, 'match');
    let label: string;
    if (line.match_kind === 'flere_bilag' || line.matched_vouchers.length > 1) {
      const numbers = line.matched_vouchers.map((v) => v.voucher_no).join(', ');
      label = t(
        `Avstemt mot ${line.matched_vouchers.length} bilag: ${numbers}`,
        `Reconciled against ${line.matched_vouchers.length} vouchers: ${numbers}`,
      );
    } else {
      const no = line.voucher_no ?? '';
      label =
        line.match_kind === 'opprettet'
          ? t(
              `Ført fra denne linjen som bilag ${no}`,
              `Posted from this line as voucher ${no}`,
            ).trim()
          : t(`Avstemt mot bilag ${no}`, `Reconciled against voucher ${no}`).trim();
    }
    row.append(node('span', label));
    if (line.voucher_reversed) {
      // Lenken står, men minst ett bilag er reversert: linjen er ikke lenger forklart.
      row.append(
        node(
          'span',
          line.matched_vouchers.length > 1
            ? t(
                'Minst ett av bilagene er reversert, så bevegelsen er ikke forklart lenger.',
                'At least one of the vouchers has been reversed, so the transaction is no longer explained.',
              )
            : t(
                'Bilaget er reversert, så bevegelsen er ikke forklart lenger.',
                'The voucher has been reversed, so the transaction is no longer explained.',
              ),
          'warning',
        ),
      );
    }
    if (mayWrite(ctx)) {
      const undo = node(
        'button',
        t('Fjern avstemmingen', 'Remove reconciliation'),
        'btn btn-ghost btn-small',
      );
      undo.type = 'button';
      undo.addEventListener('click', () => {
        undo.disabled = true;
        removeBankMatch(ctx.company.id, line.id)
          .then(() => refreshLines())
          .catch((error: unknown) => {
            undo.disabled = false;
            setStatus(
              ctx.linesStatus,
              message(
                error,
                t('Vi fikk ikke fjernet avstemmingen.', 'Could not remove the reconciliation.'),
              ),
            );
          });
      });
      row.append(undo);
    }
    return row;
  }

  function suggestionList(line: BankLine): HTMLElement {
    const list = node('ul', undefined, 'suggestions');
    for (const suggestion of line.suggestions) {
      const item = node('li', undefined, 'suggestion');
      const text = node('div');
      const title = node(
        'div',
        t(
          `${suggestion.confidence === 'sterk' ? 'Trolig' : 'Mulig'}: bilag ${suggestion.voucher_no}, ${isoDate(suggestion.occurred_on)}, ${suggestion.description}`,
          `${suggestion.confidence === 'sterk' ? 'Likely' : 'Possible'}: voucher ${suggestion.voucher_no}, ${isoDate(suggestion.occurred_on)}, ${suggestion.description}`,
        ),
      );
      text.append(
        title,
        node(
          'div',
          suggestion.reasons.map((r) => translateText(r)).join(' · '),
          'muted suggestion-reasons',
        ),
      );
      item.append(text);
      if (mayWrite(ctx)) {
        const confirm = node('button', t('Bekreft', 'Confirm'), 'btn btn-primary btn-small');
        confirm.type = 'button';
        confirm.addEventListener('click', () => {
          confirm.disabled = true;
          confirmBankMatch(ctx.company.id, line.id, suggestion.voucher_id)
            .then(() => refreshLines())
            .catch((error: unknown) => {
              confirm.disabled = false;
              setStatus(
                ctx.linesStatus,
                message(error, t('Vi fikk ikke avstemt linjen.', 'Could not reconcile the line.')),
              );
            });
        });
        item.append(confirm);
      }
      list.append(item);
    }
    return list;
  }

  function ruleSuggestionRow(line: BankLine): HTMLElement | null {
    const suggestion = line.rule_suggestion;
    if (suggestion === null) return null;
    const box = node('div', undefined, 'rule-proposal');
    const info = node('div');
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
        'btn btn-primary btn-small',
      );
      apply.type = 'button';
      apply.addEventListener('click', () => {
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
        if (!confirmed) return;
        apply.disabled = true;
        applyBankRuleToLine(ctx.company.id, line.id, { rule_id: suggestion.rule_id })
          .then(() => refreshLines())
          .catch((error: unknown) => {
            apply.disabled = false;
            setStatus(
              ctx.linesStatus,
              message(error, t('Vi fikk ikke bokført forslaget.', 'Could not post the suggestion.')),
            );
          });
      });
      box.append(apply);
    }
    return box;
  }

  /** Hva KID-en på linjen sier om fakturaen den hører til, slik serveren leste det. */
  function invoiceNote(line: BankLine): string {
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

  function invoiceSettle(line: BankLine): HTMLElement | null {
    const invoice = line.invoice;
    if (invoice === null || line.direction !== 'inn' || !mayWrite(ctx)) return null;
    if (invoice.payment_state !== 'ubetalt' && invoice.payment_state !== 'delvis_betalt') {
      return null;
    }
    const row = node('div', undefined, 'match');
    const number = invoice.document_number ?? '';
    const settle = node(
      'button',
      t(
        `Før som innbetaling på faktura ${number}`,
        `Post as incoming payment for invoice ${number}`,
      ),
      'btn btn-primary btn-small',
    );
    settle.type = 'button';
    settle.addEventListener('click', () => {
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
      if (!confirmed) return;
      settle.disabled = true;
      settleInvoiceFromBankLine(ctx.company.id, line.id, invoice.document_id)
        .then(() => refreshLines())
        .catch((error: unknown) => {
          settle.disabled = false;
          setStatus(
            ctx.linesStatus,
            message(
              error,
              t('Vi fikk ikke ført innbetalingen.', 'Could not post the incoming payment.'),
            ),
          );
        });
    });
    row.append(settle);
    return row;
  }

  function supplierInvoiceSuggestionList(line: BankLine): HTMLElement | null {
    if (line.direction !== 'ut' || line.supplier_invoice_suggestions.length === 0) return null;
    const list = node('ul', undefined, 'suggestions');
    for (const suggestion of line.supplier_invoice_suggestions) {
      const item = node('li', undefined, 'suggestion');
      const text = node('div');
      const title = node(
        'div',
        t(
          `${suggestion.confidence === 'sterk' ? 'Trolig' : 'Mulig'} leverandørfaktura: nr. ${suggestion.invoice_number} fra ${suggestion.supplier_name}, forfall ${isoDate(suggestion.due_date)}, utestående ${kroner(suggestion.outstanding)}`,
          `${suggestion.confidence === 'sterk' ? 'Likely' : 'Possible'} supplier invoice: no. ${suggestion.invoice_number} from ${suggestion.supplier_name}, due ${isoDate(suggestion.due_date)}, outstanding ${kroner(suggestion.outstanding)}`,
        ),
      );
      text.append(
        title,
        node(
          'div',
          suggestion.reasons.map((r) => translateText(r)).join(' · '),
          'muted suggestion-reasons',
        ),
      );
      item.append(text);
      if (mayWrite(ctx)) {
        const settle = node(
          'button',
          t(
            `Før som betaling av leverandørfaktura ${suggestion.invoice_number}`,
            `Post as payment of supplier invoice ${suggestion.invoice_number}`,
          ),
          'btn btn-primary btn-small',
        );
        settle.type = 'button';
        settle.addEventListener('click', () => {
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
          if (!confirmed) return;
          settle.disabled = true;
          settleSupplierInvoiceFromBankLine(
            ctx.company.id,
            line.id,
            suggestion.supplier_invoice_id,
          )
            .then(() => refreshLines())
            .catch((error: unknown) => {
              settle.disabled = false;
              setStatus(
                ctx.linesStatus,
                message(error, t('Vi fikk ikke ført betalingen.', 'Could not post the payment.')),
              );
            });
        });
        item.append(settle);
      }
      list.append(item);
    }
    return list;
  }

  function psd2BookingRow(line: BankLine): HTMLElement | null {
    const p = line.psd2_payment;
    if (!p || !p.can_book || !mayWrite(ctx)) return null;
    const bar = node('div', undefined, 'psd2-book-bar');
    const info = node('div');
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
      if (p.exchange_rate) details.push(t(`Kurs ${p.exchange_rate}`, `Rate ${p.exchange_rate}`));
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
      'btn btn-primary btn-small',
    );
    btn.type = 'button';
    btn.addEventListener('click', async () => {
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
        await refreshLines();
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
      }
    });

    bar.append(info, btn);
    return bar;
  }

  function bankDetailsControl(line: BankLine): HTMLElement | null {
    if (!line.connected_account_id || !line.bank_reference) return null;
    const row = node('div', undefined, 'line-extra-actions');
    const btn = node('button', t('Bankdetaljer', 'Bank details'), 'btn btn-ghost btn-small');
    btn.type = 'button';
    btn.addEventListener('click', () => {
      void ctx.actions.openEntryDetailsDialog(line);
    });
    row.append(btn);
    return row;
  }

  function lineItem(line: BankLine): HTMLLIElement {
    const item = node('li', undefined, 'line');
    const top = node('div', undefined, 'line-top');
    const what = node('div', undefined, 'line-what');
    const titleRow = node('div', undefined, 'line-title-row');
    titleRow.append(node('strong', describe(line)));
    if (line.psd2_payment) {
      titleRow.append(node('span', t('Betalt via PSD2', 'Paid via PSD2'), 'psd2-pill'));
    }
    what.append(titleRow);
    const meta = [isoDate(line.booking_date)];
    if (line.remittance && line.counterparty_name) meta.push(line.remittance);
    if (line.kid) meta.push(`KID ${line.kid}`);
    if (line.additional_info && line.additional_info !== describe(line)) {
      meta.push(line.additional_info);
    }
    what.append(node('div', meta.join(' · '), 'muted line-meta'));
    if (line.invoice !== null) what.append(node('div', invoiceNote(line), 'muted line-meta'));
    const amount = node(
      'span',
      signed(line),
      `line-amount ${line.direction === 'inn' ? 'amount-in' : 'amount-out'}`,
    );
    top.append(what, amount);
    item.append(top);

    const detailsRow = bankDetailsControl(line);

    if (isLineMatched(line)) {
      item.append(matchedRow(line));
      if (detailsRow !== null) item.append(detailsRow);
      return item;
    }
    const psd2BookBar = psd2BookingRow(line);
    if (psd2BookBar !== null) item.append(psd2BookBar);
    const invoice = invoiceSettle(line);
    if (invoice !== null) item.append(invoice);
    const supplierSuggestions = supplierInvoiceSuggestionList(line);
    if (supplierSuggestions !== null) item.append(supplierSuggestions);
    if (line.suggestions.length > 0) {
      item.append(suggestionList(line));
    }
    const incomingEhfs = ctx.actions.incomingEhfSuggestionList(line);
    if (incomingEhfs !== null) item.append(incomingEhfs);
    const incomingMails = ctx.actions.incomingMailSuggestionList(line);
    if (incomingMails !== null) item.append(incomingMails);
    const ruleProposal = ruleSuggestionRow(line);
    if (ruleProposal !== null) item.append(ruleProposal);
    if (
      psd2BookBar === null &&
      line.suggestions.length === 0 &&
      supplierSuggestions === null &&
      incomingEhfs === null &&
      incomingMails === null &&
      invoice === null &&
      ruleProposal === null
    ) {
      item.append(
        node(
          'p',
          t(
            'Ingen ført betaling har samme beløp i nærheten av datoen.',
            'No posted payment has the same amount near this date.',
          ),
          'muted line-meta',
        ),
      );
    }
    if (mayWrite(ctx)) item.append(createActionControls(ctx, line));
    if (detailsRow !== null) item.append(detailsRow);
    return item;
  }

  function updateBatchRulesBar(): void {
    const proposed = ctx.currentLines.filter(
      (line) => !isLineMatched(line) && line.rule_suggestion !== null,
    );
    const bar = el('#batch-rules-bar');
    if (!mayWrite(ctx) || proposed.length === 0) {
      show(bar, false);
      return;
    }
    el('#batch-rules-summary').textContent =
      proposed.length === 1
        ? t(
            '1 uavstemt linje har regelforslag klar til bekreftelse.',
            '1 unreconciled line has a rule suggestion ready for confirmation.',
          )
        : t(
            `${proposed.length} uavstemte linjer har regelforslag klare til bekreftelse.`,
            `${proposed.length} unreconciled lines have rule suggestions ready for confirmation.`,
          );
    show(bar, true);
  }

  function updateLinesPager(): void {
    const showPager = ctx.linesHasMore && ctx.currentLines.length > 0;
    show(ctx.linesPager, showPager);
    if (showPager) {
      ctx.linesPagerInfo.textContent = t(
        `Viser ${ctx.currentLines.length} bevegelser. Flere kan lastes inn.`,
        `Showing ${ctx.currentLines.length} transactions. More can be loaded.`,
      );
    }
  }

  el<HTMLButtonElement>('#batch-rules-submit').addEventListener('click', () => {
    const proposed = ctx.currentLines.filter(
      (line): line is BankLine & { rule_suggestion: NonNullable<BankLine['rule_suggestion']> } =>
        !isLineMatched(line) && line.rule_suggestion !== null,
    );
    if (proposed.length === 0) return;
    const preview = proposed
      .slice(0, 8)
      .map(
        (line) =>
          `• ${isoDate(line.booking_date)} ${signed(line)}: ${translateText(line.rule_suggestion.type_label)} (${line.rule_suggestion.rule_name})`,
      )
      .join('\n');
    const extra =
      proposed.length > 8
        ? t(`\n… og ${proposed.length - 8} flere.`, `\n… and ${proposed.length - 8} more.`)
        : '';
    const confirmed = window.confirm(
      t(
        `Bokføre ${proposed.length} banklinjer etter regelforslagene?\n\n` +
          `${preview}${extra}\n\n` +
          'Hver linje føres som eget bilag på bankens dato og beløp, og avstemmes automatisk. ' +
          'Hvis en linje feiler, avbrytes hele gruppen.',
        `Post ${proposed.length} bank lines using the suggested rules?\n\n` +
          `${preview}${extra}\n\n` +
          'Each line will be posted as its own voucher with the bank date and amount, and reconciled automatically. ' +
          'If any line fails, the entire batch is cancelled.',
      ),
    );
    if (!confirmed) return;
    const btn = el<HTMLButtonElement>('#batch-rules-submit');
    btn.disabled = true;
    setStatus(ctx.linesStatus, '');
    applyBankRulesBatch(
      ctx.company.id,
      proposed.map((line) => ({ line_id: line.id, rule_id: line.rule_suggestion.rule_id })),
    )
      .then(async (posted) => {
        setStatus(
          ctx.linesStatus,
          t(
            `Bokførte ${posted.length} banklinjer etter bankreglene.`,
            `Posted ${posted.length} bank lines using bank rules.`,
          ),
          'ok',
        );
        await refreshLines();
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.linesStatus,
          message(error, t('Vi fikk ikke bokført forslagene.', 'Could not post the suggestions.')),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  async function refreshLines(append = false): Promise<void> {
    setStatus(ctx.linesStatus, '');
    const opts = activeLineFilterOptions(ctx);
    const requestSeq = ++ctx.linesRequestSeq;
    const nextOffset = append ? ctx.linesOffset : 0;
    if (append) {
      ctx.linesMoreBtn.disabled = true;
      ctx.linesMoreBtn.textContent = t('Laster …', 'Loading …');
    }
    try {
      const page = await listBankLines(ctx.company.id, {
        ...opts,
        limit: LINES_PAGE_SIZE,
        offset: nextOffset,
      });
      if (requestSeq !== ctx.linesRequestSeq) return;
      if (append) {
        const seen = new Set(ctx.currentLines.map((item) => item.id));
        const fresh = page.filter((item) => !seen.has(item.id));
        ctx.currentLines = [...ctx.currentLines, ...fresh];
        el('#lines').append(...fresh.map(lineItem));
        ctx.linesOffset = nextOffset + page.length;
      } else {
        ctx.currentLines = page;
        ctx.linesOffset = page.length;
        el('#lines').replaceChildren(...page.map(lineItem));
      }
      ctx.linesHasMore = page.length === LINES_PAGE_SIZE;
      updateBatchRulesBar();
      updateLinesPager();
      const empty = el<HTMLDivElement>('#lines-empty');
      const filtered = hasActiveLineFilters(ctx);
      el('#lines-empty-text').textContent = filtered
        ? t('Ingen bevegelser passer med valgt filter.', 'No transactions match the selected filter.')
        : opts.status === 'uavstemt'
          ? t('Alt som er importert, er avstemt.', 'Everything imported has been reconciled.')
          : t(
              'Ingen bevegelser å vise. Importer en kontoutskrift først.',
              'No transactions to display. Import a bank statement first.',
            );
      show(empty, ctx.currentLines.length === 0);
    } catch (error: unknown) {
      if (requestSeq !== ctx.linesRequestSeq) return;
      setStatus(
        ctx.linesStatus,
        message(error, t('Vi fikk ikke hentet bevegelsene.', 'Could not load the transactions.')),
      );
    } finally {
      if (append) {
        ctx.linesMoreBtn.disabled = false;
        ctx.linesMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  }

  function rerenderLinesOnLangChange(): void {
    if (ctx.currentLines.length > 0) {
      el('#lines').replaceChildren(...ctx.currentLines.map(lineItem));
    }
  }

  ctx.filter.addEventListener('change', () => void refreshLines(false));
  ctx.linesFromInput.addEventListener('change', () => void refreshLines(false));
  ctx.linesToInput.addEventListener('change', () => void refreshLines(false));
  ctx.linesAccountSelect.addEventListener('change', () => void refreshLines(false));
  ctx.linesSearchInput.addEventListener('input', () => {
    if (ctx.linesSearchTimer !== null) window.clearTimeout(ctx.linesSearchTimer);
    ctx.linesSearchTimer = window.setTimeout(() => {
      ctx.linesSearchTimer = null;
      void refreshLines(false);
    }, 250);
  });
  ctx.linesSearchInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (ctx.linesSearchTimer !== null) {
        window.clearTimeout(ctx.linesSearchTimer);
        ctx.linesSearchTimer = null;
      }
      void refreshLines(false);
    }
  });
  ctx.linesFilterResetBtn.addEventListener('click', () => {
    ctx.linesSearchInput.value = '';
    ctx.linesFromInput.value = '';
    ctx.linesToInput.value = '';
    ctx.linesAccountSelect.value = '';
    void refreshLines(false);
  });
  ctx.linesMoreBtn.addEventListener('click', () => void refreshLines(true));

  return {
    refreshLines,
    rerenderLinesOnLangChange,
    updateBatchRulesBar,
    updateLinesPager,
  };
}
