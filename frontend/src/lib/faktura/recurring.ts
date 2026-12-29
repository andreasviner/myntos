/**
 * Recurring invoice templates list rendering, save/generate/execute/delete actions,
 * and top-level event wiring. Form controls live in `recurring_form.ts`, live
 * PDF/email preview & execution history live in `recurring_preview.ts`.
 */
import {
  ApiError,
  createRecurringInvoice,
  deleteRecurringInvoice,
  executeRecurringInvoice,
  generateDueRecurringDrafts,
  generateRecurringDraft,
  listRecurringInvoices,
  updateRecurringInvoice,
  type RecurringInvoice,
  type RecurringInvoicePayload,
} from '../api';
import {
  createRequestSequence,
  refreshAfterWrite,
  refreshFailedNotice,
  refreshSafely,
  type RequestSequence,
} from '../async_guards';
import { invoiceEligibleBankAccounts } from '../bank_account_kinds';
import { el, setStatus, show } from '../dom';
import { isoDate, todayIso } from '../format';
import { t } from '../i18n';
import { button, cell } from './dom';
import { formatMoney, localizedIntervalLabel } from './labels';
import { catalogueRatePercent } from './lines';
import {
  applyRecurringAiDraft,
  bindRecurringAiEvents,
  requestRecurringAiProposal,
} from './recurring_ai';
import {
  bindRecurringFormEvents,
  buildRecurringPayloads,
  closeRecurringForm,
  openNewRecurringForm,
  openRecurringPart,
  populateRecurringBankAccounts,
  populateRecurringParties,
  resetRecurringForm,
  setRecurringPdfStyle,
  startEditRecurring,
  syncRecurringAutomationUI,
  updateRecurringDisclosuresSummary,
} from './recurring_form';
import { formatTemplateEstimate, recurringDeliveryPillLabel } from './recurring_helpers';
import {
  bindRecurringPreviewEvents,
  clearRecurringPreview,
  closeRecurringHistory,
  openRecurringHistory,
  openRecurringPayloadPreview,
  openSavedRecurringPreview,
} from './recurring_preview';
import {
  bindRecurringSettingsEvents,
  isRecurringSetupReady,
  openRecurringSettingsSection,
  syncRecurringSettingsUI,
} from './recurring_settings';
import type { FakturaContext } from './state';

export {
  applyRecurringAiDraft,
  isRecurringSetupReady,
  populateRecurringBankAccounts,
  populateRecurringParties,
  requestRecurringAiProposal,
  resetRecurringForm,
  syncRecurringSettingsUI,
};

export function syncRecurringGateUI(ctx: FakturaContext): void {
  const company = ctx.state.company;
  const ready = isRecurringSetupReady(company);
  const gate = document.querySelector<HTMLElement>('#recurring-setup-gate');
  const gateList = document.querySelector<HTMLUListElement>('#recurring-gate-list');
  const openSettingsBtn = document.querySelector<HTMLButtonElement>('#recurring-gate-open-settings');
  const readonlyNote = document.querySelector<HTMLElement>('#recurring-gate-readonly');
  const handoffNote = document.querySelector<HTMLElement>('#recurring-gate-handoff-note');

  if (gate !== null) show(gate, !ready);

  if (!ready && gateList !== null && company !== undefined) {
    const hasBank = invoiceEligibleBankAccounts(company.bank_accounts).length > 0;
    const replyEmail = (company.email ?? '').trim();
    const hasEmail = replyEmail !== '';
    const items: { title: string; state: string; done: boolean }[] = [
      {
        title: t('Bankkonto for selskapet', 'Company bank account'),
        state: hasBank ? t('På plass', 'Set up') : t('Mangler', 'Missing'),
        done: hasBank,
      },
      {
        title: t('Svaradresse (Svar til)', 'Reply-To email'),
        state: hasEmail ? replyEmail : t('Mangler', 'Missing'),
        done: hasEmail,
      },
      {
        title: t(
          'Oppsett for faste fakturaer (standard levering og eventuell blindkopi)',
          'Recurring invoice settings (default delivery and optional blind copy)',
        ),
        state: t('Ikke bekreftet ennå', 'Not confirmed yet'),
        done: false,
      },
    ];

    gateList.replaceChildren();
    for (const item of items) {
      const li = document.createElement('li');
      li.className = 'rec-gate-item';
      if (item.done) li.dataset.done = 'true';
      const titleSpan = document.createElement('span');
      titleSpan.className = 'rec-gate-item-title';
      titleSpan.textContent = item.title;
      const stateSpan = document.createElement('span');
      stateSpan.className = 'rec-gate-item-state';
      stateSpan.textContent = item.state;
      li.append(titleSpan, stateSpan);
      gateList.append(li);
    }
  }

  if (openSettingsBtn !== null) show(openSettingsBtn, !ready && ctx.state.mayRegister);
  if (readonlyNote !== null) show(readonlyNote, !ready && !ctx.state.mayRegister);
  if (handoffNote !== null) {
    show(handoffNote, !ready && ctx.state.pendingRecurringHandoff !== null);
  }

  const hasTemplates = ctx.state.recurringTemplates.length > 0;
  if (!ready) {
    clearRecurringPreview();
    show(el('#recurring-form-card'), false);
    show(el('#recurring-list-card'), hasTemplates);
    show(el('#recurring-top-actions'), false);
    show(el('#recurring-empty-actions'), false);
    show(ctx.dom.recurringGenerateDueBtn, false);
    return;
  }

  show(el('#recurring-list-card'), true);
  show(el('#recurring-top-actions'), ctx.state.mayWrite);
  show(el('#recurring-empty-actions'), !hasTemplates && ctx.state.mayWrite);
  show(ctx.dom.recurringGenerateDueBtn, ctx.state.mayWrite && hasTemplates);
}

export function resumePendingRecurringHandoff(ctx: FakturaContext): boolean {
  const handoff = ctx.state.pendingRecurringHandoff;
  if (handoff === null || !ctx.state.mayWrite || !isRecurringSetupReady(ctx.state.company)) {
    return false;
  }
  ctx.state.pendingRecurringHandoff = null;
  ctx.actions.activateTab('faste');
  if (handoff.fast_faktura !== null) {
    applyRecurringAiDraft(ctx, handoff.fast_faktura, {
      promptText: handoff.prompt,
    });
    return true;
  }
  if (handoff.prompt) {
    show(el('#recurring-form-card'), ctx.state.mayWrite);
    const recurringFillCard = document.querySelector<HTMLDetailsElement>('#recurring-fill-card');
    if (recurringFillCard) {
      show(recurringFillCard, ctx.state.kiOffered);
      recurringFillCard.open = true;
    }
    const fillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
    if (fillText) {
      const limit = fillText.maxLength > 0 ? fillText.maxLength : 2000;
      fillText.value = handoff.prompt.slice(0, limit);
    }
    el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
    if (ctx.state.kiOffered) void requestRecurringAiProposal(ctx, handoff.level);
    return true;
  }
  return false;
}

async function saveRecurringForm(ctx: FakturaContext): Promise<void> {
  if (ctx.dom.recurringSubmitBtn.disabled) return;
  setStatus(ctx.dom.recurringFormStatus, '');
  const built = buildRecurringPayloads(ctx, { forPreview: false });
  if (!built.ok) {
    clearRecurringPreview();
    show(el('#recurring-form-card'), ctx.state.mayWrite);
    openRecurringPart(built.part);
    setStatus(ctx.dom.recurringFormStatus, built.message);
    built.focus?.();
    return;
  }

  ctx.dom.recurringSubmitBtn.disabled = true;
  const editingId = ctx.state.editingRecurringId;
  try {
    if (editingId === null) {
      for (const item of built.items) {
        await createRecurringInvoice(ctx.state.company.id, item.payload);
      }
    } else {
      await updateRecurringInvoice(
        ctx.state.company.id,
        editingId,
        built.items[0].payload as RecurringInvoicePayload,
      );
      for (const extra of built.items.slice(1)) {
        await createRecurringInvoice(ctx.state.company.id, extra.payload);
      }
    }
    clearRecurringPreview();
    closeRecurringForm(ctx);
    const n = built.items.length;
    const isAutoSend = built.items[0].payload.automation_mode === 'auto_send';
    const savedMsg =
      n > 1
        ? isAutoSend
          ? t(
              `Fast faktura lagret med automatisk utsending for ${n} kunder.`,
              `Recurring invoice saved with automatic sending for ${n} customers.`,
            )
          : t(`Fast faktura lagret for ${n} kunder.`, `Recurring invoice saved for ${n} customers.`)
        : isAutoSend
          ? t(
              'Fast faktura lagret med automatisk utsending. Første utsending skjer på valgt fakturadato.',
              'Recurring invoice saved with automatic sending. The first send runs on the chosen invoice date.',
            )
          : editingId === null
            ? t('Fast faktura lagret.', 'Recurring invoice saved.')
            : t('Fast faktura oppdatert.', 'Recurring invoice updated.');
    await refreshAfterWrite(() => refreshRecurring(ctx), ctx.dom.recurringStatus, savedMsg);
    el('#recurring-list-card').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (error: unknown) {
    const msg =
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke lagre malen.', 'Could not save the template.');
    if (!el('#recurring-preview-card').hidden) {
      setStatus(el('#recurring-preview-status'), msg);
    } else {
      setStatus(ctx.dom.recurringFormStatus, msg);
    }
  } finally {
    ctx.dom.recurringSubmitBtn.disabled = false;
  }
}

export function renderRecurring(ctx: FakturaContext): void {
  ctx.dom.recurringBody.replaceChildren();
  const today = todayIso();
  let dueCount = 0;

  for (const tpl of ctx.state.recurringTemplates) {
    const isDue = tpl.active && tpl.next_issue_date <= today;
    if (isDue) dueCount += 1;

    const row = document.createElement('tr');
    if (!tpl.active) row.className = 'rec-inactive';

    const titleTd = document.createElement('td');
    const titleWrap = document.createElement('div');
    titleWrap.className = 'rec-title-cell';
    const titleStrong = document.createElement('strong');
    titleStrong.textContent = tpl.title;
    titleStrong.setAttribute('data-no-translate', '');
    const titleSub = document.createElement('span');
    titleSub.className = 'rec-title-sub';
    const estimate = formatTemplateEstimate(tpl, (code) => catalogueRatePercent(ctx, code));
    titleSub.textContent = `${localizedIntervalLabel(tpl.interval)} · ${estimate}`;
    titleWrap.append(titleStrong, titleSub);
    titleTd.append(titleWrap);

    const deliveryTd = document.createElement('td');
    const deliveryBadge = document.createElement('span');
    deliveryBadge.className = 'badge';
    deliveryBadge.textContent = recurringDeliveryPillLabel(
      tpl.automation_mode,
      tpl.delivery_channel,
    );
    deliveryTd.append(deliveryBadge);

    const nextTd = cell(isoDate(tpl.next_issue_date));
    nextTd.className = 'rec-date-cell';

    const statusTd = document.createElement('td');
    const statusBadge = document.createElement('span');
    statusBadge.className = 'badge';
    statusBadge.textContent = !tpl.active
      ? t('Pauset', 'Paused')
      : tpl.last_run_status === 'feilet' && tpl.failure_count > 0
        ? t('Feilet', 'Failed')
        : isDue
          ? t('Forfalt nå', 'Due now')
          : t('Aktiv', 'Active');
    statusTd.append(statusBadge);
    if (tpl.last_run_error) {
      const errSpan = document.createElement('span');
      errSpan.className = 'rec-err-hint';
      errSpan.textContent = tpl.last_run_error;
      statusTd.append(errSpan);
    }

    const actTd = document.createElement('td');
    const wrap = document.createElement('div');
    wrap.className = 'rec-actions';
    wrap.append(
      button(t('Forhåndsvis', 'Preview'), () => {
        void openSavedRecurringPreview(ctx, tpl, {
          onEditSaved: (item) => startEditRecurring(ctx, item),
          onRunSaved: async (item) => {
            if (item.automation_mode === 'auto_send') {
              await runExecuteSingle(ctx, item);
            } else {
              await runGenerateSingle(ctx, item);
            }
          },
        });
      }),
    );

    if (ctx.state.mayWrite && tpl.active) {
      if (tpl.automation_mode === 'auto_send') {
        const runBtn = button(t('Kjør nå', 'Run now'), () => {
          void runExecuteSingle(ctx, tpl, runBtn);
        });
        wrap.append(runBtn);
      } else {
        const genBtn = button(t('Opprett utkast nå', 'Create draft now'), () => {
          void runGenerateSingle(ctx, tpl, genBtn);
        });
        wrap.append(genBtn);
      }
    }

    wrap.append(
      button(t('Historikk', 'History'), () => {
        void openRecurringHistory(ctx, tpl);
      }),
    );

    if (ctx.state.mayWrite) {
      const toggleBtn = button(tpl.active ? t('Pause', 'Pause') : t('Aktiver', 'Activate'), () => {
        void toggleRecurringActive(ctx, tpl, toggleBtn);
      });
      const delBtn = button(t('Slett', 'Delete'), () => {
        void removeRecurring(ctx, tpl, delBtn);
      });
      wrap.append(
        button(t('Rediger', 'Edit'), () => startEditRecurring(ctx, tpl)),
        toggleBtn,
        delBtn,
      );
    }
    actTd.append(wrap);

    const partyCell = cell(tpl.party_name);
    partyCell.setAttribute('data-no-translate', '');
    row.append(titleTd, partyCell, deliveryTd, nextTd, statusTd, actTd);
    ctx.dom.recurringBody.append(row);
  }

  const badge = el('#recurring-due-badge');
  badge.textContent = String(dueCount);
  show(badge, dueCount > 0);
  const hasTemplates = ctx.state.recurringTemplates.length > 0;
  show(el('#recurring-table-wrap'), hasTemplates);
  show(el('#recurring-empty'), !hasTemplates);
  syncRecurringGateUI(ctx);
}

const recurringRefreshSequences = new WeakMap<FakturaContext, RequestSequence>();

function recurringRefreshSequence(ctx: FakturaContext): RequestSequence {
  let seq = recurringRefreshSequences.get(ctx);
  if (seq === undefined) {
    seq = createRequestSequence();
    recurringRefreshSequences.set(ctx, seq);
  }
  return seq;
}

export async function refreshRecurring(ctx: FakturaContext): Promise<void> {
  const seq = recurringRefreshSequence(ctx);
  const ticket = seq.next();
  const companyId = ctx.state.company.id;
  const templates = await listRecurringInvoices(companyId);
  if (!seq.isCurrent(ticket) || ctx.state.company.id !== companyId) return;
  ctx.state.recurringTemplates = templates;
  renderRecurring(ctx);
}

export async function runGenerateSingle(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  if (trigger) trigger.disabled = true;
  setStatus(ctx.dom.recurringStatus, t('Oppretter fakturautkast …', 'Creating invoice draft …'), 'ok');
  try {
    const result = await generateRecurringDraft(ctx.state.company.id, tpl.id);
    clearRecurringPreview();
    const draftAmount = formatMoney(result.draft.gross_total, result.draft.currency_code);
    await refreshAfterWrite(
      () => Promise.all([ctx.actions.refresh(), refreshRecurring(ctx)]),
      ctx.dom.recurringStatus,
      t(
        `Opprettet fakturautkast for «${tpl.title}» (${draftAmount}). Gå til fanen Fakturaer for å se over og utstede.`,
        `Created invoice draft for "${tpl.title}" (${draftAmount}). Go to the Invoices tab to review and issue.`,
      ),
    );
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke opprette utkast.', 'Could not create draft.'),
    );
  } finally {
    if (trigger) trigger.disabled = false;
  }
}

export async function runExecuteSingle(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  const isFutureDate = tpl.next_issue_date > todayIso();
  const confirmed = window.confirm(
    isFutureDate
      ? t(
          `Neste fakturadato for «${tpl.title}» (${isoDate(tpl.next_issue_date)}) ligger frem i tid. Vil du opprette et fakturautkast datert i dag i stedet? Ingenting bokføres eller sendes før du godkjenner utkastet.`,
          `The next invoice date for "${tpl.title}" (${isoDate(tpl.next_issue_date)}) is in the future. Create an invoice draft dated today instead? Nothing is posted or sent until you approve the draft.`,
        )
      : t(
          `Utstede og sende «${tpl.title}» til ${tpl.party_name} nå? Fakturaen får fakturanummer, bokføres og sendes etter malens innstillinger.`,
          `Issue and send "${tpl.title}" to ${tpl.party_name} now? The invoice will receive a number, be posted to the ledger, and be delivered according to the template settings.`,
        ),
  );
  if (!confirmed) return;
  if (trigger) trigger.disabled = true;
  const statusTarget = el('#recurring-preview-card').hidden
    ? ctx.dom.recurringStatus
    : el('#recurring-preview-status');
  setStatus(
    statusTarget,
    isFutureDate
      ? t('Oppretter fakturautkast …', 'Creating invoice draft …')
      : t('Utsteder og sender faktura …', 'Issuing and sending invoice …'),
    'ok',
  );
  try {
    const result = await executeRecurringInvoice(ctx.state.company.id, tpl.id);
    clearRecurringPreview();
    const summary = result.run.delivery_summary ?? t('Utstedt.', 'Issued.');
    const message =
      result.document.status === 'utkast'
        ? t(
            `Opprettet fakturautkast for «${tpl.title}»: ${summary}. Gå til fanen Fakturaer for å se over og utstede.`,
            `Created invoice draft for "${tpl.title}": ${summary}. Go to the Invoices tab to review and issue.`,
          )
        : t(
            `Faktura ${result.document.document_number ?? ''} for «${tpl.title}»: ${summary}`,
            `Invoice ${result.document.document_number ?? ''} for "${tpl.title}": ${summary}`,
          );
    const tone = result.run.status === 'delvis_sendt' ? 'error' : 'ok';
    setStatus(ctx.dom.recurringStatus, message, tone);
    await refreshSafely(
      () => Promise.all([ctx.actions.refresh(), refreshRecurring(ctx)]),
      () => setStatus(ctx.dom.recurringStatus, refreshFailedNotice(message), tone),
    );
  } catch (error: unknown) {
    setStatus(
      statusTarget,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke kjøre den faste fakturaen.', 'Could not execute the recurring invoice.'),
    );
  } finally {
    if (trigger) trigger.disabled = false;
  }
}

export async function toggleRecurringActive(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  if (trigger) trigger.disabled = true;
  try {
    const nextActive = !tpl.active;
    await updateRecurringInvoice(ctx.state.company.id, tpl.id, { active: nextActive });
    await refreshAfterWrite(
      () => refreshRecurring(ctx),
      ctx.dom.recurringStatus,
      nextActive
        ? t(`Aktiverte «${tpl.title}».`, `Activated "${tpl.title}".`)
        : t(`Satt «${tpl.title}» på pause.`, `Paused "${tpl.title}".`),
    );
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke oppdatere malen.', 'Could not update the template.'),
    );
  } finally {
    if (trigger) trigger.disabled = false;
  }
}

export async function removeRecurring(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  if (
    !window.confirm(
      t(`Slette den faste fakturaen «${tpl.title}»?`, `Delete recurring invoice "${tpl.title}"?`),
    )
  )
    return;
  if (trigger) trigger.disabled = true;
  try {
    await deleteRecurringInvoice(ctx.state.company.id, tpl.id);
    if (ctx.state.editingRecurringId === tpl.id) closeRecurringForm(ctx);
    closeRecurringHistory();
    await refreshAfterWrite(
      () => refreshRecurring(ctx),
      ctx.dom.recurringStatus,
      t(`Slettet «${tpl.title}».`, `Deleted "${tpl.title}".`),
    );
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke slette malen.', 'Could not delete the template.'),
    );
  } finally {
    if (trigger) trigger.disabled = false;
  }
}

export function bindRecurringEvents(ctx: FakturaContext): void {
  bindRecurringPreviewEvents(ctx);
  bindRecurringFormEvents(ctx);
  bindRecurringAiEvents(ctx);
  bindRecurringSettingsEvents(ctx, {
    onSettingsSaved: () => {
      syncRecurringGateUI(ctx);
      if (el('#recurring-form-card').hidden) {
        resetRecurringForm(ctx);
      } else {
        syncRecurringAutomationUI(ctx);
      }
      resumePendingRecurringHandoff(ctx);
    },
  });

  document.querySelector<HTMLButtonElement>('#recurring-gate-open-settings')?.addEventListener(
    'click',
    () => openRecurringSettingsSection(ctx, { focusEmail: true }),
  );

  el('#recurring-open-new').addEventListener('click', () => openNewRecurringForm(ctx));
  el('#recurring-empty-new').addEventListener('click', () => openNewRecurringForm(ctx));

  el('#recurring-preview-btn').addEventListener('click', () => {
    setStatus(ctx.dom.recurringFormStatus, '');
    const built = buildRecurringPayloads(ctx, { forPreview: true });
    if (!built.ok) {
      openRecurringPart(built.part);
      setStatus(ctx.dom.recurringFormStatus, built.message);
      built.focus?.();
      return;
    }
    void openRecurringPayloadPreview(
      ctx,
      built.items,
      () => saveRecurringForm(ctx),
      (style) => {
        setRecurringPdfStyle(ctx, style);
        updateRecurringDisclosuresSummary(ctx);
      },
    );
  });

  ctx.dom.recurringGenerateDueBtn.addEventListener('click', () => {
    if (ctx.dom.recurringGenerateDueBtn.disabled) return;
    ctx.dom.recurringGenerateDueBtn.disabled = true;
    setStatus(
      ctx.dom.recurringStatus,
      t('Oppretter forfalte fakturautkast …', 'Creating due invoice drafts …'),
      'ok',
    );
    void generateDueRecurringDrafts(ctx.state.company.id)
      .then((results) =>
        refreshAfterWrite(
          () => Promise.all([ctx.actions.refresh(), refreshRecurring(ctx)]),
          ctx.dom.recurringStatus,
          results.length === 0
            ? t(
                'Ingen aktive faste fakturaer er forfalt per i dag.',
                'No active recurring invoices are due today.',
              )
            : t(
                `Opprettet ${results.length} fakturautkast. Åpne fanen Fakturaer for å kontrollere og utstede dem.`,
                results.length === 1
                  ? 'Created 1 invoice draft. Open the Invoices tab to review and issue it.'
                  : `Created ${results.length} invoice drafts. Open the Invoices tab to review and issue them.`,
              ),
        ),
      )
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.recurringStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke opprette forfalte utkast.', 'Could not create due drafts.'),
        );
      })
      .finally(() => {
        ctx.dom.recurringGenerateDueBtn.disabled = false;
      });
  });

  ctx.dom.recurringForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void saveRecurringForm(ctx);
  });
}
