/**
 * Payment reminders, formal purring, debt collection notices, and bad-debt write-offs.
 */
import { normaliseAmount } from '../amount';
import {
  ApiError,
  createInvoiceReminder,
  getInvoiceReminders,
  previewInvoiceReminder,
  writeOffInvoice,
  type Faktura,
  type ReminderKind,
  type ReminderOverview,
  type ReminderPreviewResponse,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import { defaultReminderKind } from '../purring';
import { fillDefinitionList } from './dom';
import { createDownloadButton, downloadReminderPdf } from './downloads';
import {
  formatMoney,
  localizedRatePercent,
  localizedReminderKindHint,
  localizedReminderKindLabel,
  localizedReminderSubmitLabel,
  localizedSummarizeReminderPosting,
} from './labels';
import type { FakturaContext } from './state';

export function closeReminder(ctx: FakturaContext): void {
  ctx.state.reminding = null;
  ctx.state.reminderOverview = null;
  ctx.state.reminderPreviewSeq += 1;
  show(ctx.dom.reminderCard, false);
  ctx.actions.syncOpenRowState();
}

export async function openReminder(ctx: FakturaContext, item: Faktura): Promise<void> {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  closeWriteOff(ctx);
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  ctx.state.reminding = item;
  el('#reminder-title').textContent = t(
    `Purring og inkassovarsel for faktura ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Reminder and collection notice for invoice ${item.document_number ?? ''} to ${item.buyer_name}`,
  );
  setStatus(
    ctx.dom.reminderStatus,
    t('Henter purringsstatus …', 'Loading reminder status …'),
    'ok',
  );
  show(ctx.dom.reminderForm, false);
  show(el('#reminder-closed'), true);
  show(el('#reminder-history'), false);
  show(el('#reminder-preview-box'), false);
  show(ctx.dom.reminderCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.reminderCard, wasCompact);

  try {
    const overview = await getInvoiceReminders(ctx.state.company.id, item.id);
    if (ctx.state.reminding?.id !== item.id) return;
    ctx.state.reminderOverview = overview;
    setStatus(ctx.dom.reminderStatus, '');
    renderReminderOverview(ctx, overview, true);
  } catch (error: unknown) {
    if (ctx.state.reminding?.id !== item.id) return;
    setStatus(
      ctx.dom.reminderStatus,
      error instanceof ApiError
        ? error.message
        : t(
            'Vi fikk ikke hentet purringer for fakturaen.',
            'Could not load reminders for the invoice.',
          ),
    );
  }
}

export function renderReminderOverview(ctx: FakturaContext, overview: ReminderOverview, resetInputs: boolean): void {
  const elig = overview.eligibility;
  const summaryRows: [string, string, 'grand' | 'warn' | null][] = [
    [t('Opprinnelig beløp', 'Original amount'), kroner(elig.invoice_total), null],
    [t('Betalt', 'Paid'), kroner(elig.paid), null],
  ];
  if (/[1-9]/.test(elig.reminder_charges)) {
    summaryRows.push([
      t('Tidligere gebyr/renter', 'Previous fees/interest'),
      kroner(elig.reminder_charges),
      null,
    ]);
  }
  if (/[1-9]/.test(elig.written_off)) {
    summaryRows.push([t('Tapsført', 'Written off'), kroner(elig.written_off), null]);
  }
  summaryRows.push(
    [t('Gjenstående hovedstol', 'Remaining principal'), kroner(elig.remaining_principal), null],
    [
      t('Totalt utestående', 'Total outstanding'),
      kroner(elig.outstanding),
      elig.days_overdue > 0 ? 'warn' : 'grand',
    ],
    [
      t('Forfallsdato', 'Due date'),
      elig.due_date === null ? '-' : isoDate(elig.due_date),
      null,
    ],
    [
      t('Dager over forfall', 'Days overdue'),
      elig.days_overdue > 0
        ? t(
            `${elig.days_overdue} dager`,
            elig.days_overdue === 1 ? '1 day' : `${elig.days_overdue} days`,
          )
        : t('Ikke forfalt', 'Not overdue'),
      elig.days_overdue > 0 ? 'warn' : null,
    ],
    [
      t('Maks purregebyr i dag', 'Max reminder fee today'),
      elig.fee_allowed
        ? t(
            `${kroner(elig.max_legal_fee)} (1/20 av inkassosats ${kroner(elig.inkassosats)})`,
            `${kroner(elig.max_legal_fee)} (1/20 of debt collection rate ${kroner(elig.inkassosats)})`,
          )
        : kroner('0.00'),
      null,
    ],
    [
      t('Lovbestemt forsinkelsesrente', 'Statutory late-payment interest'),
      `${localizedRatePercent(elig.statutory_interest_rate)} p.a.`,
      null,
    ],
  );
  if (elig.write_off_voucher_no !== null && elig.write_off_date !== null) {
    summaryRows.push([
      t('Tapsføring', 'Write-off'),
      t(
        `Bilag ${elig.write_off_voucher_no} (${isoDate(elig.write_off_date)})`,
        `Voucher ${elig.write_off_voucher_no} (${isoDate(elig.write_off_date)})`,
      ),
      null,
    ]);
  }
  fillDefinitionList(el<HTMLDListElement>('#reminder-summary'), summaryRows);

  const list = el<HTMLUListElement>('#reminder-list');
  list.replaceChildren();
  for (const rem of overview.reminders) {
    const li = document.createElement('li');
    const kindSpan = document.createElement('span');
    kindSpan.className = 'amount';
    kindSpan.textContent = t(
      `${localizedReminderKindLabel(rem.kind)} nr. ${rem.sequence_no}`,
      `${localizedReminderKindLabel(rem.kind)} #${rem.sequence_no}`,
    );
    const details: string[] = [
      t(`sendt ${isoDate(rem.sent_date)}`, `sent ${isoDate(rem.sent_date)}`),
      t(`ny frist ${isoDate(rem.new_due_date)}`, `new due date ${isoDate(rem.new_due_date)}`),
      t(`totalt ${kroner(rem.total_amount)}`, `total ${kroner(rem.total_amount)}`),
    ];
    if (/[1-9]/.test(rem.fee_amount)) {
      details.push(t(`gebyr ${kroner(rem.fee_amount)}`, `fee ${kroner(rem.fee_amount)}`));
    }
    if (/[1-9]/.test(rem.interest_amount)) {
      details.push(
        t(`rente ${kroner(rem.interest_amount)}`, `interest ${kroner(rem.interest_amount)}`),
      );
    }
    if (rem.voucher_no !== null) {
      details.push(
        rem.voucher_reversed
          ? t(
              `bilag ${rem.voucher_no} (reversert)`,
              `voucher ${rem.voucher_no} (reversed)`,
            )
          : t(`bilag ${rem.voucher_no}`, `voucher ${rem.voucher_no}`),
      );
    }
    li.append(
      kindSpan,
      details.join(', '),
      createDownloadButton(t('Last ned PDF', 'Download PDF'), 'btn-link', (btn) =>
        downloadReminderPdf(
          ctx.state.company.id,
          overview.document_id,
          rem,
          btn,
          ctx.dom.reminderStatus,
        ),
      ),
    );
    list.append(li);
  }
  show(el('#reminder-history'), overview.reminders.length > 0);

  const editable = ctx.state.mayWrite && elig.can_remind;
  show(ctx.dom.reminderForm, editable);
  show(el('#reminder-closed'), !editable);

  if (!editable) {
    if (elig.reason_not_eligible !== null) {
      setStatus(ctx.dom.reminderStatus, elig.reason_not_eligible, 'ok');
    }
    return;
  }

  if (resetInputs) {
    const today = todayIso();
    ctx.dom.reminderSentInput.value = today;
    ctx.dom.reminderSentInput.max = today;
    ctx.dom.reminderKindSelect.value = defaultReminderKind(elig);
    ctx.dom.reminderInterestInput.checked = false;
    ctx.dom.reminderNoteInput.value = '';
    ctx.dom.reminderDueInput.value = '';
    ctx.dom.reminderFeeInput.value = '';
  }
  updateReminderKindHints(ctx);
  void refreshReminderPreview(ctx, true);
}

export function selectedReminderKind(ctx: FakturaContext): ReminderKind {
  const raw = ctx.dom.reminderKindSelect.value;
  if (raw === 'purring' || raw === 'inkassovarsel') return raw;
  return 'betalingspaminnelse';
}

export function updateReminderKindHints(ctx: FakturaContext): void {
  const kind = selectedReminderKind(ctx);
  el('#reminder-kind-hint').textContent = localizedReminderKindHint(kind);
  ctx.dom.reminderSubmit.textContent = localizedReminderSubmitLabel(kind);
  const isInformal = kind === 'betalingspaminnelse';
  ctx.dom.reminderFeeInput.disabled = isInformal;
  if (isInformal) {
    ctx.dom.reminderFeeInput.value = '0.00';
    el('#reminder-fee-hint').textContent = t(
      'Betalingspåminnelse har alltid 0,00 kr i purregebyr.',
      'A payment reminder always carries NOK 0.00 in reminder fee.',
    );
  }
}

export async function refreshReminderPreview(ctx: FakturaContext, syncDefaults: boolean): Promise<void> {
  const target = ctx.state.reminding;
  if (target === null) return;
  const seq = ++ctx.state.reminderPreviewSeq;
  const kind = selectedReminderKind(ctx);
  const sentDate = ctx.dom.reminderSentInput.value || todayIso();

  let feeAmount: string | null = null;
  if (kind === 'betalingspaminnelse') {
    feeAmount = '0.00';
  } else if (!syncDefaults) {
    const typed = ctx.dom.reminderFeeInput.value.trim();
    if (typed !== '') {
      const parsed = normaliseAmount(typed);
      if (parsed === null || parsed.startsWith('-')) {
        setStatus(
          el('#reminder-blocked'),
          t(
            'Purregebyret må være et beløp på 0,00 eller mer.',
            'The reminder fee must be an amount of 0.00 or more.',
          ),
        );
        ctx.dom.reminderSubmit.disabled = true;
        return;
      }
      feeAmount = parsed;
    }
  }

  const newDueDate = !syncDefaults && ctx.dom.reminderDueInput.value !== '' ? ctx.dom.reminderDueInput.value : null;

  try {
    const preview = await previewInvoiceReminder(ctx.state.company.id, target.id, {
      kind,
      sent_date: sentDate,
      new_due_date: newDueDate,
      fee_amount: feeAmount,
      include_interest: ctx.dom.reminderInterestInput.checked,
    });
    if (seq !== ctx.state.reminderPreviewSeq || ctx.state.reminding?.id !== target.id) return;
    renderReminderPreview(ctx, preview, syncDefaults);
  } catch (error: unknown) {
    if (seq !== ctx.state.reminderPreviewSeq || ctx.state.reminding?.id !== target.id) return;
    show(el('#reminder-preview-box'), true);
    el<HTMLDListElement>('#reminder-preview-summary').replaceChildren();
    el('#reminder-posting-note').textContent = '';
    show(el('#reminder-statutory-notice'), false);
    show(el('#reminder-warnings'), false);
    setStatus(
      el('#reminder-blocked'),
      error instanceof ApiError
        ? error.message
        : t('Forhåndsvisningen feilet.', 'Preview failed.'),
    );
    ctx.dom.reminderSubmit.disabled = true;
  }
}

export function renderReminderPreview(ctx: FakturaContext, preview: ReminderPreviewResponse, syncDefaults: boolean): void {
  if (syncDefaults) {
    ctx.dom.reminderDueInput.value = preview.new_due_date;
    ctx.dom.reminderFeeInput.value = preview.fee_amount;
  }
  if (preview.kind !== 'betalingspaminnelse') {
    el('#reminder-fee-hint').textContent =
      /[1-9]/.test(preview.max_legal_fee)
        ? t(
            `Lovlig maksgrense for denne purringen er ${kroner(preview.max_legal_fee)}.`,
            `Statutory maximum fee for this reminder is ${kroner(preview.max_legal_fee)}.`,
          )
        : t(
            'Purregebyr kan ikke legges på dette varselet (0,00 kr).',
            'A reminder fee cannot be added to this notice (NOK 0.00).',
          );
  }
  el('#reminder-interest-hint').textContent =
    preview.interest_days > 0 && ctx.dom.reminderInterestInput.checked
      ? t(
          `${preview.interest_days} dager med ${localizedRatePercent(preview.interest_rate)} p.a. på hovedstol ${kroner(preview.principal_amount)}.`,
          `${preview.interest_days} ${preview.interest_days === 1 ? 'day' : 'days'} at ${localizedRatePercent(preview.interest_rate)} p.a. on principal ${kroner(preview.principal_amount)}.`,
        )
      : ctx.state.reminderOverview !== null
        ? t(
            `Foreslått lovbestemt rente i dag: ${kroner(ctx.state.reminderOverview.eligibility.suggested_interest)} (${localizedRatePercent(ctx.state.reminderOverview.eligibility.statutory_interest_rate)} p.a.).`,
            `Suggested statutory interest today: ${kroner(ctx.state.reminderOverview.eligibility.suggested_interest)} (${localizedRatePercent(ctx.state.reminderOverview.eligibility.statutory_interest_rate)} p.a.).`,
          )
        : '';

  const rows: [string, string, 'grand' | 'warn' | null][] = [
    [t('Gjenstående hovedstol', 'Remaining principal'), kroner(preview.principal_amount), null],
    [t('Purregebyr (0 % mva)', 'Reminder fee (0% VAT)'), kroner(preview.fee_amount), null],
    [
      t('Forsinkelsesrente (0 % mva)', 'Late-payment interest (0% VAT)'),
      preview.interest_days > 0
        ? t(
            `${kroner(preview.interest_amount)} (${preview.interest_days} dager, ${localizedRatePercent(preview.interest_rate)})`,
            `${kroner(preview.interest_amount)} (${preview.interest_days} ${preview.interest_days === 1 ? 'day' : 'days'}, ${localizedRatePercent(preview.interest_rate)})`,
          )
        : kroner(preview.interest_amount),
      null,
    ],
    [t('Ny forfallsdato', 'New due date'), isoDate(preview.new_due_date), null],
    [t('Totalt å betale', 'Total due'), kroner(preview.total_amount), 'grand'],
  ];
  fillDefinitionList(el<HTMLDListElement>('#reminder-preview-summary'), rows);
  el('#reminder-posting-note').textContent = localizedSummarizeReminderPosting(preview);

  const notice = el<HTMLParagraphElement>('#reminder-statutory-notice');
  notice.textContent =
    preview.statutory_notice === null
      ? ''
      : t(
          `Lovpålagt inkassovarseltekst på PDF: «${preview.statutory_notice}»`,
          `Mandatory debt collection notice text on PDF: "${preview.statutory_notice}"`,
        );
  show(notice, preview.statutory_notice !== null);

  const warningsList = el<HTMLUListElement>('#reminder-warnings');
  warningsList.replaceChildren();
  for (const warning of preview.warnings) {
    const li = document.createElement('li');
    li.textContent = warning;
    warningsList.append(li);
  }
  show(warningsList, preview.warnings.length > 0);

  const blocked = el<HTMLParagraphElement>('#reminder-blocked');
  if (preview.blocking_reason !== null) {
    setStatus(blocked, preview.blocking_reason);
  } else {
    show(blocked, false);
  }
  show(el('#reminder-preview-box'), true);
  ctx.dom.reminderSubmit.disabled = !preview.allowed;
}

export async function submitReminder(ctx: FakturaContext): Promise<void> {
  const target = ctx.state.reminding;
  if (target === null || ctx.dom.reminderSubmit.disabled) return;
  const kind = selectedReminderKind(ctx);
  const sentDate = ctx.dom.reminderSentInput.value || todayIso();
  const newDueDate = ctx.dom.reminderDueInput.value || null;
  let feeAmount: string | null = '0.00';
  if (kind !== 'betalingspaminnelse') {
    const typed = ctx.dom.reminderFeeInput.value.trim();
    if (typed !== '') {
      const parsed = normaliseAmount(typed);
      if (parsed === null || parsed.startsWith('-')) {
        setStatus(
          ctx.dom.reminderStatus,
          t(
            'Purregebyret må være et beløp på 0,00 eller mer.',
            'The reminder fee must be an amount of 0.00 or more.',
          ),
        );
        return;
      }
      feeAmount = parsed;
    } else {
      feeAmount = null;
    }
  }
  const note = ctx.dom.reminderNoteInput.value.trim() || null;
  ctx.dom.reminderSubmit.disabled = true;
  setStatus(
    ctx.dom.reminderStatus,
    t('Oppretter purring og arkiverer PDF …', 'Creating reminder and archiving PDF …'),
    'ok',
  );
  let created;
  try {
    created = await createInvoiceReminder(ctx.state.company.id, target.id, {
      kind,
      sent_date: sentDate,
      new_due_date: newDueDate,
      fee_amount: feeAmount,
      include_interest: ctx.dom.reminderInterestInput.checked,
      note,
    });
  } catch (error: unknown) {
    if (ctx.state.reminding?.id === target.id) {
      setStatus(
        ctx.dom.reminderStatus,
        error instanceof ApiError
          ? error.message
          : t('Purringen ble ikke opprettet.', 'Could not create the reminder.'),
      );
      ctx.dom.reminderSubmit.disabled = false;
    }
    return;
  }
  // Keep post-create overview refresh outside the create try/catch so a reload
  // hiccup or panel close never reports a created reminder as failed.
  const voucherNote =
    created.voucher_no !== null
      ? t(
          ` Bilag ${created.voucher_no} er bokført.`,
          ` Voucher ${created.voucher_no} has been posted.`,
        )
      : '';
  const createdMsg = t(
    `${localizedReminderKindLabel(created.kind)} nr. ${created.sequence_no} er opprettet og PDF er arkivert.${voucherNote}`,
    `${localizedReminderKindLabel(created.kind)} #${created.sequence_no} has been created and the PDF is archived.${voucherNote}`,
  );
  if (ctx.state.reminding?.id === target.id) {
    try {
      const overview = await getInvoiceReminders(ctx.state.company.id, target.id);
      if (ctx.state.reminding?.id === target.id) {
        ctx.state.reminderOverview = overview;
        renderReminderOverview(ctx, overview, true);
        setStatus(ctx.dom.reminderStatus, createdMsg, 'ok');
      }
    } catch {
      if (ctx.state.reminding?.id === target.id) {
        setStatus(ctx.dom.reminderStatus, createdMsg, 'ok');
      }
    }
  }
  await ctx.actions.refreshAfterPayment();
}

export function closeWriteOff(ctx: FakturaContext): void {
  ctx.state.writingOff = null;
  show(ctx.dom.writeOffCard, false);
  ctx.actions.syncOpenRowState();
}

export function openWriteOff(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  closeReminder(ctx);
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  ctx.state.writingOff = item;
  el('#writeoff-title').textContent = t(
    `Tapsfør fordring for faktura ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Write off receivable for invoice ${item.document_number ?? ''} to ${item.buyer_name}`,
  );
  show(ctx.dom.writeOffStatus, false);
  fillDefinitionList(el<HTMLDListElement>('#writeoff-summary'), [
    [t('Fakturanummer', 'Invoice number'), item.document_number ?? '-', null],
    [t('Kjøper', 'Buyer'), item.buyer_name, null],
    [t('Opprinnelig beløp', 'Original amount'), formatMoney(item.gross_total, item.currency_code), null],
    [
      t('Utestående som tapsføres', 'Outstanding to write off'),
      formatMoney(item.outstanding ?? item.gross_total, item.currency_code),
      'warn',
    ],
  ]);
  const today = todayIso();
  ctx.dom.writeOffDateInput.value = today;
  ctx.dom.writeOffDateInput.max = today;
  ctx.dom.writeOffDateInput.min = item.issue_date ?? '';
  const syncWriteOffVat = (): void => {
    const vatActive = isVatActiveOn(ctx.state.company, ctx.dom.writeOffDateInput.value || today);
    ctx.dom.writeOffVatInput.checked = vatActive;
    ctx.dom.writeOffVatInput.disabled = !vatActive;
    el('#writeoff-vat-hint').textContent = vatActive
      ? t(
          'Tilbakefører mva forholdsmessig på avgiftspliktige linjer (konto 2710). Purregebyr og renter føres uten mva.',
          'Reclaims VAT proportionally on VAT-liable lines (account 2710). Reminder fees and interest are posted without VAT.',
        )
      : t(
          'Selskapet er ikke mva-registrert på tapsføringsdatoen, så hele beløpet føres som tap på konto 7830.',
          'The company is not VAT-registered on the write-off date, so the entire amount is posted as bad debt on account 7830.',
        );
  };
  ctx.dom.writeOffDateInput.onchange = syncWriteOffVat;
  syncWriteOffVat();
  ctx.dom.writeOffReasonInput.value = '';
  show(ctx.dom.writeOffForm, true);
  show(el('#writeoff-done'), false);
  ctx.dom.writeOffSubmit.disabled = false;
  show(ctx.dom.writeOffCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.writeOffCard, wasCompact);
}

export async function submitWriteOff(ctx: FakturaContext): Promise<void> {
  const target = ctx.state.writingOff;
  if (target === null || ctx.dom.writeOffSubmit.disabled) return;
  const writtenOffOn = ctx.dom.writeOffDateInput.value || todayIso();
  const reclaimVat = ctx.dom.writeOffVatInput.checked && isVatActiveOn(ctx.state.company, writtenOffOn);
  const reason = ctx.dom.writeOffReasonInput.value.trim() || null;

  ctx.dom.writeOffSubmit.disabled = true;
  setStatus(ctx.dom.writeOffStatus, t('Bokfører tapsføring …', 'Posting bad-debt write-off …'), 'ok');
  try {
    const result = await writeOffInvoice(ctx.state.company.id, target.id, {
      written_off_on: writtenOffOn,
      reclaim_vat: reclaimVat,
      reason,
    });
    if (ctx.state.writingOff?.id === target.id) {
      show(ctx.dom.writeOffForm, false);
      show(el('#writeoff-done'), true);
      const vatNote =
        /[1-9]/.test(result.vat_reclaimed)
          ? t(
              ` og ${kroner(result.vat_reclaimed)} i tilbakeført mva (tap på krav, konto 2710)`,
              ` and ${kroner(result.vat_reclaimed)} in reclaimed VAT (bad debt, account 2710)`,
            )
          : '';
      setStatus(
        ctx.dom.writeOffStatus,
        t(
          `Faktura ${result.document_number} er tapsført med bilag ${result.voucher_no}: ${kroner(result.net_loss)} på konto 7830${vatNote}.`,
          `Invoice ${result.document_number} has been written off with voucher ${result.voucher_no}: ${kroner(result.net_loss)} on account 7830${vatNote}.`,
        ),
        'ok',
      );
    }
  } catch (error: unknown) {
    if (ctx.state.writingOff?.id === target.id) {
      setStatus(
        ctx.dom.writeOffStatus,
        error instanceof ApiError
          ? error.message
          : t('Tapsføringen feilet.', 'Write-off failed.'),
      );
      ctx.dom.writeOffSubmit.disabled = false;
    }
    return;
  }
  await ctx.actions.refreshAfterPayment();
}

export function bindRemindersWriteoffEvents(ctx: FakturaContext): void {
  ctx.dom.reminderKindSelect.addEventListener('change', () => {
    updateReminderKindHints(ctx);
    void refreshReminderPreview(ctx, true);
  });

  ctx.dom.reminderSentInput.addEventListener('change', () => {
    void refreshReminderPreview(ctx, true);
  });

  ctx.dom.reminderDueInput.addEventListener('change', () => {
    void refreshReminderPreview(ctx, false);
  });

  ctx.dom.reminderFeeInput.addEventListener('change', () => {
    void refreshReminderPreview(ctx, false);
  });

  ctx.dom.reminderInterestInput.addEventListener('change', () => {
    void refreshReminderPreview(ctx, false);
  });

  ctx.dom.reminderForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitReminder(ctx);
  });

  for (const close of document.querySelectorAll<HTMLButtonElement>('[data-reminder-close]')) {
    close.addEventListener('click', () => closeReminder(ctx));
  }

  ctx.dom.writeOffForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitWriteOff(ctx);
  });

  for (const close of document.querySelectorAll<HTMLButtonElement>('[data-writeoff-close]')) {
    close.addEventListener('click', () => closeWriteOff(ctx));
  }
}
