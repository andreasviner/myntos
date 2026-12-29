/**
 * Native modal dialog controller for booking securities ledger events (`kjop`,
 * `salg`, `utbytte`, `verdiendring`), viewing transaction history with
 * audit-trail reversals, and reversing inter-account transfers.
 */
import {
  ApiError,
  postSecurityDividend,
  postSecurityPurchase,
  postSecuritySale,
  postSecurityValuation,
  reverseAccountTransfer,
  reverseSecurityEvent,
  type AccountTransferItem,
  type OwnedSecurity,
  type SecurityCostMethod,
  type SecurityTransaction,
} from '../api';
import { refreshAfterWrite, refreshSafely, refreshFailedNotice } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import {
  formatQuantity,
  normalizePositiveQuantity,
  oreToDecimalString,
  parseApiDecimalToOre,
  parseDecimalToOre,
  previewDividendNetOre,
  previewPurchaseTotalOre,
  previewSaleEstimate,
  previewValuationDeltaOre,
  securityEventTypeLabel,
} from '../verdipapirer';
import {
  decimalInput,
  markNoTranslate,
  populatePaymentAccountSelect,
  verdVoucherHref,
  type SecurityDialogMode,
  type VerdipapirContext,
} from './state';

const PANELS: Record<SecurityDialogMode, string> = {
  kjop: '#dlg-panel-kjop',
  salg: '#dlg-panel-salg',
  utbytte: '#dlg-panel-utbytte',
  verdiendring: '#dlg-panel-verdi',
  historikk: '#dlg-panel-historikk',
  reverser_overforing: '#dlg-panel-rev-transfer',
};

export interface SecurityDialogController {
  openForSecurity: (
    mode: Exclude<SecurityDialogMode, 'reverser_overforing'>,
    sec: OwnedSecurity,
  ) => void;
  openForTransferReversal: (transfer: AccountTransferItem) => void;
}

export function bindSecurityDialogs(ctx: VerdipapirContext): SecurityDialogController {
  const dialog = el<HTMLDialogElement>('#sec-action-dialog');
  const titleEl = el('#dlg-title');
  const subEl = el('#dlg-sub');
  const statusEl = el<HTMLParagraphElement>('#dlg-status');

  let activeSecurity: OwnedSecurity | null = null;
  let activeTransfer: AccountTransferItem | null = null;
  let dialogSessionId = 0;

  function showOnly(mode: SecurityDialogMode): void {
    for (const [key, selector] of Object.entries(PANELS)) {
      show(el(selector), key === mode);
    }
  }

  function updatePurchasePreview(): void {
    const out = el('#kjop-preview');
    if (!activeSecurity) {
      show(out, false);
      return;
    }
    const res = previewPurchaseTotalOre(
      el<HTMLInputElement>('#kjop-gross').value,
      el<HTMLInputElement>('#kjop-fee').value,
    );
    if (!res) {
      show(out, false);
      return;
    }
    const payAcc = el<HTMLSelectElement>('#kjop-pay').value || '1920';
    const tot = kroner(oreToDecimalString(res.totalOre));
    out.textContent = t(
      `Bokføring: Debet ${activeSecurity.account_code} ${tot} · Kredit ${payAcc} ${tot} (kurtasje inngår i kostpris)`,
      `Posting: Debit ${activeSecurity.account_code} ${tot} · Credit ${payAcc} ${tot} (brokerage fee capitalised into cost basis)`,
    );
    show(out, true);
  }

  function updateSalePreview(): void {
    const out = el('#salg-preview');
    if (!activeSecurity) {
      show(out, false);
      return;
    }
    const est = previewSaleEstimate({
      ownedQty: activeSecurity.quantity,
      ownedCost: activeSecurity.acquisition_cost,
      sellQtyRaw: el<HTMLInputElement>('#salg-qty').value,
      grossRaw: el<HTMLInputElement>('#salg-gross').value,
      feeRaw: el<HTMLInputElement>('#salg-fee').value,
    });
    if (!est) {
      show(out, false);
      return;
    }
    const method = el<HTMLSelectElement>('#salg-method').value as SecurityCostMethod;
    const glLabel =
      est.estimatedGainLossOre >= 0n ? t('Estimert gevinst', 'Estimated gain') : t('Estimert tap', 'Estimated loss');
    const fifoHint =
      method === 'fifo'
        ? t(' (eksakt FIFO beregnes ved bokføring)', ' (exact FIFO calculated on posting)')
        : '';
    out.textContent = t(
      `Netto utbetaling: ${kroner(oreToDecimalString(est.netProceedsOre))} · Snitt kostpris: ${kroner(oreToDecimalString(est.estimatedCostBasisOre))} · ${glLabel}: ${kroner(oreToDecimalString(est.estimatedGainLossOre))}${fifoHint}`,
      `Net proceeds: ${kroner(oreToDecimalString(est.netProceedsOre))} · Avg cost basis: ${kroner(oreToDecimalString(est.estimatedCostBasisOre))} · ${glLabel}: ${kroner(oreToDecimalString(est.estimatedGainLossOre))}${fifoHint}`,
    );
    show(out, true);
  }

  function updateDividendPreview(): void {
    const out = el('#utb-preview');
    const res = previewDividendNetOre(
      el<HTMLInputElement>('#utb-gross').value,
      el<HTMLInputElement>('#utb-tax').value,
    );
    if (!res) {
      show(out, false);
      return;
    }
    const payAcc = el<HTMLSelectElement>('#utb-pay').value || '1920';
    const incAcc = el<HTMLSelectElement>('#utb-income').value || '8090';
    const parts = [
      t(`Debet ${payAcc}: ${kroner(oreToDecimalString(res.netOre))}`, `Debit ${payAcc}: ${kroner(oreToDecimalString(res.netOre))}`),
    ];
    if (res.taxOre > 0n) {
      parts.push(
        t(`Debet 8179 (kildeskatt): ${kroner(oreToDecimalString(res.taxOre))}`, `Debit 8179 (withholding tax): ${kroner(oreToDecimalString(res.taxOre))}`),
      );
    }
    parts.push(
      t(`Kredit ${incAcc}: ${kroner(oreToDecimalString(res.grossOre))}`, `Credit ${incAcc}: ${kroner(oreToDecimalString(res.grossOre))}`),
    );
    out.textContent = parts.join(' · ');
    show(out, true);
  }

  function updateValuationPreview(): void {
    const out = el('#verdi-preview');
    if (!activeSecurity) {
      show(out, false);
      return;
    }
    const curBook = activeSecurity.book_value ?? activeSecurity.acquisition_cost;
    const res = previewValuationDeltaOre(curBook, el<HTMLInputElement>('#verdi-new').value);
    if (!res || res.deltaOre === 0n) {
      show(out, false);
      return;
    }
    const isFixed = activeSecurity.account_code.startsWith('13');
    const costOre = parseApiDecimalToOre(activeSecurity.acquisition_cost) ?? 0n;
    if (isFixed && res.nextOre > costOre) {
      out.textContent = t(
        `Anleggsmidler på ${activeSecurity.account_code} kan ikke oppskrives over historisk kostpris (${kroner(activeSecurity.acquisition_cost)}).`,
        `Fixed-asset securities on ${activeSecurity.account_code} cannot be written up above historical cost (${kroner(activeSecurity.acquisition_cost)}).`,
      );
      show(out, true);
      return;
    }
    if (res.deltaOre < 0n) {
      const lossAcc = isFixed ? '8115' : '8100';
      const amt = kroner(oreToDecimalString(-res.deltaOre));
      out.textContent = t(
        `Nedskrivning: Debet ${lossAcc} ${amt} · Kredit ${activeSecurity.account_code} ${amt}`,
        `Write-down: Debit ${lossAcc} ${amt} · Credit ${activeSecurity.account_code} ${amt}`,
      );
    } else {
      const amt = kroner(oreToDecimalString(res.deltaOre));
      out.textContent = t(
        `Oppskrivning: Debet ${activeSecurity.account_code} ${amt} · Kredit 8080 ${amt}`,
        `Write-up: Debit ${activeSecurity.account_code} ${amt} · Credit 8080 ${amt}`,
      );
    }
    show(out, true);
  }

  function renderHistoryList(sec: OwnedSecurity): void {
    const list = el<HTMLDivElement>('#historikk-list');
    const txs: SecurityTransaction[] = [...(sec.transactions ?? [])].sort((a, b) =>
      b.event_date.localeCompare(a.event_date) || b.id - a.id,
    );
    if (txs.length === 0) {
      const p = document.createElement('p');
      p.className = 'muted';
      p.textContent = t('Ingen bokførte hendelser på dette verdipapiret ennå.', 'No posted transactions on this security yet.');
      list.replaceChildren(p);
      return;
    }

    const writable = ctx.mayWrite();
    list.replaceChildren(
      ...txs.map((tx) => {
        const card = document.createElement('article');
        card.className = tx.reversed ? 'tx-item tx-reversed' : 'tx-item';

        const head = document.createElement('div');
        head.className = 'tx-item-head';
        const left = document.createElement('div');
        const badge = document.createElement('span');
        badge.className = 'pill pill-accent';
        badge.textContent = securityEventTypeLabel(tx.event_type);
        const dateSpan = document.createElement('span');
        dateSpan.className = 'tx-date';
        dateSpan.textContent = ` ${isoDate(tx.event_date)}`;
        left.append(badge, dateSpan);

        const right = document.createElement('div');
        right.className = 'tx-voucher-wrap';
        if (tx.voucher_no) {
          const vLink = document.createElement('a');
          vLink.href = verdVoucherHref(tx.voucher_no, tx.event_date);
          vLink.className = 'voucher-link';
          vLink.textContent = tx.voucher_no;
          right.append(vLink);
        }
        if (tx.reversed) {
          const rev = document.createElement('span');
          rev.className = 'pill pill-muted';
          rev.textContent = tx.reversal_voucher_no
            ? t(`Reversert (${tx.reversal_voucher_no})`, `Reversed (${tx.reversal_voucher_no})`)
            : t('Reversert', 'Reversed');
          right.append(' ', rev);
        }
        head.append(left, right);

        const details = document.createElement('div');
        details.className = 'tx-meta';
        const bits: string[] = [];
        const qtyStr = formatQuantity(tx.quantity);
        if (qtyStr !== '0') bits.push(t(`Antall: ${qtyStr}`, `Qty: ${qtyStr}`));
        bits.push(t(`Beløp: ${kroner(tx.gross_amount)}`, `Amount: ${kroner(tx.gross_amount)}`));
        if ((parseApiDecimalToOre(tx.fee_amount) ?? 0n) > 0n) {
          bits.push(t(`Kurtasje: ${kroner(tx.fee_amount)}`, `Fee: ${kroner(tx.fee_amount)}`));
        }
        if ((parseApiDecimalToOre(tx.withholding_tax) ?? 0n) > 0n) {
          bits.push(t(`Kildeskatt: ${kroner(tx.withholding_tax)}`, `Withholding tax: ${kroner(tx.withholding_tax)}`));
        }
        if ((parseApiDecimalToOre(tx.realized_gain_loss) ?? 0n) !== 0n) {
          bits.push(t(`Gevinst/tap: ${kroner(tx.realized_gain_loss)}`, `Gain/loss: ${kroner(tx.realized_gain_loss)}`));
        }
        if (tx.payment_account_number) {
          bits.push(t(`Konto ${tx.payment_account_number}`, `Account ${tx.payment_account_number}`));
        }
        details.textContent = bits.join(' · ');
        card.append(head, details);

        if (tx.note) {
          const noteP = document.createElement('div');
          noteP.className = 'muted small-sub';
          noteP.textContent = tx.note;
          markNoTranslate(noteP);
          card.append(noteP);
        }

        if (writable && !tx.reversed && tx.transaction_id !== null) {
          const revDetails = document.createElement('details');
          revDetails.className = 'tx-rev-details';
          const summary = document.createElement('summary');
          summary.textContent = t('Reverser bilag', 'Reverse voucher');

          const revForm = document.createElement('form');
          revForm.className = 'tx-rev-form';
          const input = document.createElement('input');
          input.type = 'text';
          input.minLength = 10;
          input.maxLength = 500;
          input.required = true;
          input.setAttribute(
            'aria-label',
            t('Begrunnelse for reversering', 'Reason for reversal'),
          );
          input.placeholder = t(
            'Begrunnelse (minst 10 tegn, f.eks. ført på feil dato)',
            'Explanation (at least 10 chars, e.g. booked on wrong date)',
          );
          const submit = document.createElement('button');
          submit.type = 'submit';
          submit.className = 'btn btn-ghost btn-small';
          submit.textContent = t('Bekreft reversering', 'Confirm reversal');
          revForm.append(input, submit);

          revForm.addEventListener('submit', (e) => {
            e.preventDefault();
            if (!ctx.mayWrite() || submit.disabled) return;
            const explanation = input.value.trim();
            if (explanation.length < 10) {
              setStatus(
                statusEl,
                t('Begrunnelsen må være minst 10 tegn.', 'Explanation must be at least 10 characters.'),
              );
              return;
            }
            const sessionAtSubmit = dialogSessionId;
            submit.disabled = true;
            setStatus(statusEl, '');
            void reverseSecurityEvent(ctx.company.id, tx.id, explanation)
              .then(async (res) => {
                const msg = t(
                  `Hendelsen er reversert med bilag ${res.voucher_no}.`,
                  `Transaction reversed with voucher ${res.voucher_no}.`,
                );
                if (sessionAtSubmit === dialogSessionId) setStatus(statusEl, msg, 'ok');
                const ok = await refreshSafely(ctx.refresh, () => {
                  if (sessionAtSubmit === dialogSessionId) {
                    setStatus(statusEl, refreshFailedNotice(msg), 'ok');
                  }
                });
                if (ok && sessionAtSubmit === dialogSessionId) {
                  const refreshed = ctx.securities.find((s) => s.id === sec.id);
                  if (refreshed) {
                    activeSecurity = refreshed;
                    renderHistoryList(refreshed);
                  }
                }
              })
              .catch((error: unknown) => {
                if (sessionAtSubmit !== dialogSessionId) return;
                setStatus(
                  statusEl,
                  error instanceof ApiError
                    ? error.message
                    : t('Klarte ikke å reversere hendelsen.', 'Could not reverse the transaction.'),
                );
              })
              .finally(() => {
                submit.disabled = false;
              });
          });

          revDetails.append(summary, revForm);
          card.append(revDetails);
        }

        return card;
      }),
    );
  }

  // Bind live preview listeners
  for (const id of ['#kjop-gross', '#kjop-fee', '#kjop-pay']) {
    el(id).addEventListener('input', updatePurchasePreview);
    el(id).addEventListener('change', updatePurchasePreview);
  }
  for (const id of ['#salg-qty', '#salg-gross', '#salg-fee', '#salg-method']) {
    el(id).addEventListener('input', updateSalePreview);
    el(id).addEventListener('change', updateSalePreview);
  }
  el('#salg-all-btn').addEventListener('click', () => {
    if (!activeSecurity) return;
    el<HTMLInputElement>('#salg-qty').value = formatQuantity(activeSecurity.quantity);
    updateSalePreview();
  });
  for (const id of ['#utb-gross', '#utb-tax', '#utb-pay', '#utb-income']) {
    el(id).addEventListener('input', updateDividendPreview);
    el(id).addEventListener('change', updateDividendPreview);
  }
  el('#verdi-new').addEventListener('input', updateValuationPreview);

  // Close & clean reset
  el('#dlg-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    dialogSessionId += 1;
    setStatus(statusEl, '');
    activeSecurity = null;
    activeTransfer = null;
  });

  // Submit: Kjøp
  el<HTMLFormElement>('#form-kjop').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!ctx.mayWrite() || !activeSecurity) return;
    const btn = el<HTMLButtonElement>('#kjop-submit');
    if (btn.disabled) return;
    setStatus(statusEl, '');
    const dateVal = el<HTMLInputElement>('#kjop-date').value;
    const qty = normalizePositiveQuantity(el<HTMLInputElement>('#kjop-qty').value);
    const prev = previewPurchaseTotalOre(
      el<HTMLInputElement>('#kjop-gross').value,
      el<HTMLInputElement>('#kjop-fee').value,
    );
    if (!dateVal || qty === null || prev === null) {
      setStatus(
        statusEl,
        t(
          'Oppgi dato, antall over 0 og gyldig kjøpesum (samt eventuell kurtasje).',
          'Enter date, quantity above 0, and a valid purchase amount (plus optional fee).',
        ),
      );
      return;
    }
    const sessionAtSubmit = dialogSessionId;
    btn.disabled = true;
    void postSecurityPurchase(ctx.company.id, activeSecurity.id, {
      event_date: dateVal,
      quantity: qty,
      gross_amount: oreToDecimalString(prev.grossOre),
      fee_amount: oreToDecimalString(prev.feeOre),
      payment_account: el<HTMLSelectElement>('#kjop-pay').value || null,
      note: el<HTMLInputElement>('#kjop-note').value.trim() || null,
    })
      .then(async (res) => {
        if (sessionAtSubmit === dialogSessionId && dialog.open) dialog.close();
        await refreshAfterWrite(
          ctx.refresh,
          el<HTMLParagraphElement>('#sec-status'),
          t(
            `Kjøp bokført som bilag ${res.voucher_no}.`,
            `Purchase posted as voucher ${res.voucher_no}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        if (sessionAtSubmit !== dialogSessionId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å bokføre kjøpet.', 'Could not post the purchase.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  // Submit: Salg
  el<HTMLFormElement>('#form-salg').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!ctx.mayWrite() || !activeSecurity) return;
    const btn = el<HTMLButtonElement>('#salg-submit');
    if (btn.disabled) return;
    setStatus(statusEl, '');
    const dateVal = el<HTMLInputElement>('#salg-date').value;
    const qty = normalizePositiveQuantity(el<HTMLInputElement>('#salg-qty').value);
    const grossOre = parseDecimalToOre(el<HTMLInputElement>('#salg-gross').value);
    const feeOre = parseDecimalToOre(el<HTMLInputElement>('#salg-fee').value);
    if (!dateVal || qty === null || grossOre === null || grossOre <= 0n || feeOre === null || feeOre < 0n) {
      setStatus(
        statusEl,
        t(
          'Oppgi dato, antall over 0 og gyldig salgssum.',
          'Enter date, quantity above 0, and a valid sale amount.',
        ),
      );
      return;
    }
    const sessionAtSubmit = dialogSessionId;
    btn.disabled = true;
    void postSecuritySale(ctx.company.id, activeSecurity.id, {
      event_date: dateVal,
      quantity: qty,
      gross_amount: oreToDecimalString(grossOre),
      fee_amount: oreToDecimalString(feeOre),
      payment_account: el<HTMLSelectElement>('#salg-pay').value || null,
      cost_method: el<HTMLSelectElement>('#salg-method').value as SecurityCostMethod,
      note: el<HTMLInputElement>('#salg-note').value.trim() || null,
    })
      .then(async (res) => {
        if (sessionAtSubmit === dialogSessionId && dialog.open) dialog.close();
        await refreshAfterWrite(
          ctx.refresh,
          el<HTMLParagraphElement>('#sec-status'),
          t(
            `Salg bokført som bilag ${res.voucher_no} (gevinst/tap: ${kroner(res.event.realized_gain_loss)}).`,
            `Sale posted as voucher ${res.voucher_no} (gain/loss: ${kroner(res.event.realized_gain_loss)}).`,
          ),
        );
      })
      .catch((error: unknown) => {
        if (sessionAtSubmit !== dialogSessionId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å bokføre salget.', 'Could not post the sale.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  // Submit: Utbytte
  el<HTMLFormElement>('#form-utbytte').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!ctx.mayWrite() || !activeSecurity) return;
    const btn = el<HTMLButtonElement>('#utb-submit');
    if (btn.disabled) return;
    setStatus(statusEl, '');
    const dateVal = el<HTMLInputElement>('#utb-date').value;
    const prev = previewDividendNetOre(
      el<HTMLInputElement>('#utb-gross').value,
      el<HTMLInputElement>('#utb-tax').value,
    );
    if (!dateVal || prev === null) {
      setStatus(
        statusEl,
        t(
          'Oppgi dato, brutto utbytte over 0 og eventuell kildeskatt.',
          'Enter date, gross dividend above 0, and optional withholding tax.',
        ),
      );
      return;
    }
    const sessionAtSubmit = dialogSessionId;
    btn.disabled = true;
    void postSecurityDividend(ctx.company.id, activeSecurity.id, {
      event_date: dateVal,
      gross_amount: oreToDecimalString(prev.grossOre),
      withholding_tax: oreToDecimalString(prev.taxOre),
      payment_account: el<HTMLSelectElement>('#utb-pay').value || null,
      income_account: el<HTMLSelectElement>('#utb-income').value || null,
      note: el<HTMLInputElement>('#utb-note').value.trim() || null,
    })
      .then(async (res) => {
        if (sessionAtSubmit === dialogSessionId && dialog.open) dialog.close();
        await refreshAfterWrite(
          ctx.refresh,
          el<HTMLParagraphElement>('#sec-status'),
          t(
            `Utbytte bokført som bilag ${res.voucher_no}.`,
            `Dividend posted as voucher ${res.voucher_no}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        if (sessionAtSubmit !== dialogSessionId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å bokføre utbyttet.', 'Could not post the dividend.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  // Submit: Verdiendring
  el<HTMLFormElement>('#form-verdi').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!ctx.mayWrite() || !activeSecurity) return;
    const btn = el<HTMLButtonElement>('#verdi-submit');
    if (btn.disabled) return;
    setStatus(statusEl, '');
    const dateVal = el<HTMLInputElement>('#verdi-date').value;
    const nextOre = parseDecimalToOre(el<HTMLInputElement>('#verdi-new').value);
    if (!dateVal || nextOre === null || nextOre < 0n) {
      setStatus(
        statusEl,
        t('Oppgi dato og en gyldig ny bokført verdi (0 kr eller høyere).', 'Enter date and a valid new book value (0 or higher).'),
      );
      return;
    }
    const sessionAtSubmit = dialogSessionId;
    btn.disabled = true;
    void postSecurityValuation(ctx.company.id, activeSecurity.id, {
      event_date: dateVal,
      new_book_value: oreToDecimalString(nextOre),
      note: el<HTMLInputElement>('#verdi-note').value.trim() || null,
    })
      .then(async (res) => {
        if (sessionAtSubmit === dialogSessionId && dialog.open) dialog.close();
        await refreshAfterWrite(
          ctx.refresh,
          el<HTMLParagraphElement>('#sec-status'),
          t(
            `Verdiendring bokført som bilag ${res.voucher_no}.`,
            `Valuation adjustment posted as voucher ${res.voucher_no}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        if (sessionAtSubmit !== dialogSessionId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å bokføre verdiendringen.', 'Could not post the valuation adjustment.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  // Submit: Reverser kontooverføring
  el<HTMLFormElement>('#form-rev-transfer').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!ctx.mayWrite() || !activeTransfer) return;
    const btn = el<HTMLButtonElement>('#rev-transfer-submit');
    if (btn.disabled) return;
    setStatus(statusEl, '');
    const explanation = el<HTMLInputElement>('#rev-transfer-reason').value.trim();
    if (explanation.length < 10) {
      setStatus(
        statusEl,
        t('Begrunnelsen må være minst 10 tegn.', 'Explanation must be at least 10 characters.'),
      );
      return;
    }
    const sessionAtSubmit = dialogSessionId;
    btn.disabled = true;
    void reverseAccountTransfer(ctx.company.id, activeTransfer.voucher_id, explanation)
      .then(async (res) => {
        if (sessionAtSubmit === dialogSessionId && dialog.open) dialog.close();
        await refreshAfterWrite(
          ctx.refresh,
          el<HTMLParagraphElement>('#transfer-status'),
          t(
            `Overføringen er reversert med bilag ${res.voucher_no}.`,
            `Transfer reversed with voucher ${res.voucher_no}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        if (sessionAtSubmit !== dialogSessionId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å reversere overføringen.', 'Could not reverse the transfer.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  return {
    openForSecurity(mode, sec) {
      dialogSessionId += 1;
      activeSecurity = sec;
      activeTransfer = null;
      setStatus(statusEl, '');
      showOnly(mode);

      const accounts = ctx.overview?.broker_accounts ?? [];
      const preferredPay = sec.broker_account_number ?? null;

      if (mode === 'kjop') {
        titleEl.textContent = t(`Bokfør kjøp · ${sec.name}`, `Post purchase · ${sec.name}`);
        subEl.textContent = t(
          `Konto ${sec.account_code} · Nåværende beholdning: ${formatQuantity(sec.quantity)} stk`,
          `Account ${sec.account_code} · Current holding: ${formatQuantity(sec.quantity)} units`,
        );
        el<HTMLFormElement>('#form-kjop').reset();
        el<HTMLInputElement>('#kjop-date').value = todayIso();
        el<HTMLInputElement>('#kjop-fee').value = '0,00';
        populatePaymentAccountSelect(el<HTMLSelectElement>('#kjop-pay'), accounts, {
          preferred: preferredPay,
          preferNonDomestic: true,
        });
        updatePurchasePreview();
      } else if (mode === 'salg') {
        titleEl.textContent = t(`Bokfør salg · ${sec.name}`, `Post sale · ${sec.name}`);
        subEl.textContent = t(
          `Beholdning: ${formatQuantity(sec.quantity)} stk · Kostpris: ${kroner(sec.acquisition_cost)}`,
          `Holding: ${formatQuantity(sec.quantity)} units · Cost basis: ${kroner(sec.acquisition_cost)}`,
        );
        el<HTMLFormElement>('#form-salg').reset();
        el<HTMLInputElement>('#salg-date').value = todayIso();
        el<HTMLInputElement>('#salg-fee').value = '0,00';
        populatePaymentAccountSelect(el<HTMLSelectElement>('#salg-pay'), accounts, {
          preferred: preferredPay,
          preferNonDomestic: true,
        });
        updateSalePreview();
      } else if (mode === 'utbytte') {
        titleEl.textContent = t(`Bokfør utbytte · ${sec.name}`, `Post dividend · ${sec.name}`);
        subEl.textContent = sec.fritaksmetoden_eligible
          ? t(
              'Omfattet av fritaksmetoden (3 %-regelen beregnes automatisk i skattemeldingen).',
              'Covered by the exemption method (the 3% rule is calculated automatically in the tax return).',
            )
          : t('Skattepliktig utbytte / avkastning.', 'Taxable dividend / return.');
        el<HTMLFormElement>('#form-utbytte').reset();
        el<HTMLInputElement>('#utb-date').value = todayIso();
        el<HTMLInputElement>('#utb-tax').value = '0,00';
        el<HTMLSelectElement>('#utb-income').value =
          sec.account_code === '1800' ? '8050' : '8090';
        populatePaymentAccountSelect(el<HTMLSelectElement>('#utb-pay'), accounts, {
          preferred: preferredPay,
          preferNonDomestic: true,
        });
        updateDividendPreview();
      } else if (mode === 'verdiendring') {
        titleEl.textContent = t(`Markedsverdi og verdiendring · ${sec.name}`, `Valuation adjustment · ${sec.name}`);
        const curBook = sec.book_value ?? sec.acquisition_cost;
        subEl.textContent = t(
          `Konto ${sec.account_code} · Kostpris: ${kroner(sec.acquisition_cost)} · Bokført nå: ${kroner(curBook)}`,
          `Account ${sec.account_code} · Cost basis: ${kroner(sec.acquisition_cost)} · Current book value: ${kroner(curBook)}`,
        );
        el<HTMLFormElement>('#form-verdi').reset();
        el<HTMLInputElement>('#verdi-date').value = `${ctx.year}-12-31`;
        el<HTMLInputElement>('#verdi-new').value = decimalInput(curBook);
        updateValuationPreview();
      } else {
        titleEl.textContent = t(`Hendelseslogg · ${sec.name}`, `Transaction history · ${sec.name}`);
        subEl.textContent = t(
          `Alle bokførte bilag i journal VERD for ${sec.name}.`,
          `All posted vouchers in journal VERD for ${sec.name}.`,
        );
        renderHistoryList(sec);
      }

      if (!dialog.open) dialog.showModal();
    },

    openForTransferReversal(transfer) {
      dialogSessionId += 1;
      activeSecurity = null;
      activeTransfer = transfer;
      setStatus(statusEl, '');
      showOnly('reverser_overforing');
      titleEl.textContent = t(
        `Reverser overføring · ${transfer.voucher_no}`,
        `Reverse transfer · ${transfer.voucher_no}`,
      );
      subEl.textContent = `${isoDate(transfer.occurred_on)} · ${transfer.from_account} → ${transfer.to_account} · ${kroner(transfer.amount)}`;
      el<HTMLFormElement>('#form-rev-transfer').reset();
      if (!dialog.open) dialog.showModal();
    },
  };
}
