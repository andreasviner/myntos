/**
 * AI invoice proposal fill flow («Fyll ut med KI»), KI field/line marking,
 * Enhetsregisteret AS buyer confirmation, and live streaming progress for /faktura/.
 */
import {
  ApiError,
  draftFakturaStreaming,
  type FakturaDraft,
  type KiLevel,
  type RegisterBuyerSuggestion,
} from '../api';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import {
  acceptRegisterBuyerSuggestion,
  describeFill,
  FILLABLE_FIELDS,
  planFill,
  planLineFill,
  shouldAskRegisterBuyerSuggestion,
  shouldAutoAcceptRegisterBuyerSuggestion,
  type ExistingFormLine,
  type FillableField,
  type FillPlan,
  type FormState,
} from '../invoice-proposal';
import { mountInlineThinking, type LiveThinkingController } from '../kithinking';
import { getBuyerField, readFormField, setBuyerField, writeFormField } from './buyer_fields';
import {
  applyClarificationOptionToDraft,
  buildClarificationFollowUpPrompt,
  getDraftClarifications,
} from './clarifications';
import { shouldAutoOpenCompactReview } from './compact_review';
import { setChecked, value } from './dom';
import { renderDraftClarificationCard } from './inline_invoice_views';
import { parseTaxSelectValue } from './labels';
import type { FakturaContext } from './state';

/**
 * Show the full invoice form underneath the KI box, one-way until reset.
 *
 * Mirrors /kontantstrom/: once KI has produced a proposal or the user chose
 * manual entry, all invoice fields stay visible so nothing folds away while
 * they are editing.
 */
export function revealFormFields(ctx: FakturaContext): void {
  ctx.dom.fakturaFields.hidden = false;
  ctx.dom.manualRow.hidden = true;
}

export function resetFormFieldsVisibility(ctx: FakturaContext): void {
  if (ctx.state.kiOffered) {
    ctx.dom.fakturaFields.hidden = true;
    ctx.dom.manualRow.hidden = false;
  } else {
    revealFormFields(ctx);
  }
}

function escapeAttrSelector(value: string): string {
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
    return CSS.escape(value);
  }
  return value.replace(/[^A-Za-z0-9_-]/g, '\\$&');
}

export function markKi(ctx: FakturaContext, name: string): void {
  const escaped = escapeAttrSelector(name);
  const field = ctx.dom.form
    .querySelector(`[name="${escaped}"], [data-buyer-field="${escaped}"]`)
    ?.closest<HTMLElement>('.field');
  if (field !== null && field !== undefined) field.dataset.source = 'ki';
  if (name === 'note') ctx.dom.noteDetails.dataset.source = 'ki';
}

export function unmarkKi(ctx: FakturaContext, node: Element): void {
  const field = node.closest<HTMLElement>('.field');
  if (field?.dataset.source === 'ki') delete field.dataset.source;
  if (node.getAttribute('name') === 'note') delete ctx.dom.noteDetails.dataset.source;
  const line = node.closest<HTMLElement>('.line');
  if (line?.dataset.source === 'ki') {
    delete line.dataset.source;
    line.querySelector('.line-source')?.remove();
  }
}

export function clearKiMarks(ctx: FakturaContext): void {
  for (const field of ctx.dom.form.querySelectorAll<HTMLElement>('.field[data-source="ki"]')) {
    delete field.dataset.source;
  }
  delete ctx.dom.noteDetails.dataset.source;
}

export function formState(ctx: FakturaContext): FormState {
  const values = Object.fromEntries(
    FILLABLE_FIELDS.map((name) => [name, readFormField(ctx, name)]),
  ) as Record<FillableField, string>;
  return {
    partyId: ctx.dom.partySelect.value,
    untouchedPartyId: ctx.state.untouchedPartyId,
    values,
    untouched: ctx.state.untouched,
  };
}

export function applyFill(ctx: FakturaContext, plan: FillPlan): void {
  if (plan.partyId !== null) {
    ctx.dom.partySelect.value = String(plan.partyId);
    ctx.state.untouchedPartyId = String(plan.partyId);
    markKi(ctx, 'party_id');
  } else if (plan.clearParty) {
    ctx.dom.partySelect.value = '';
    ctx.state.untouchedPartyId = undefined;
  }
  const filled = Object.entries(plan.fields) as [FillableField, string][];
  for (const [name, text] of filled) {
    writeFormField(ctx, name, text);
    ctx.state.untouched[name] = text;
  }
  if (plan.fields.note !== undefined) {
    ctx.dom.noteDetails.open = true;
  }
  if (plan.business !== null) setChecked(ctx.dom, 'buyer_is_business', plan.business);
  // Slått opp i Enhetsregisteret uten syntetisk DOM-input-event, slik at
  // registeret fyller tomme adressefelt uten å få nettleseren til å tolke
  // kundens adresse som en manuelt utfylt personlig adresse.
  if (plan.fields.buyer_orgnr !== undefined) {
    ctx.actions.lookupBuyerOrgnr(plan.fields.buyer_orgnr);
  }
  for (const [name] of filled) markKi(ctx, name);
  if (plan.partyId !== null || Object.keys(plan.fields).some((f) => f.startsWith('buyer_'))) {
    ctx.state.buyerEditOpen = false;
    ctx.state.buyerSearchOpen = false;
  }
  if (plan.fields.delivery_date !== undefined) ctx.actions.syncInvoiceVatState();
  ctx.actions.updateBuyerContext();
  ctx.actions.updateNoteSummary();
  ctx.actions.updateAdvancedSummary();
}

export function clearPendingBuyerSuggestion(ctx: FakturaContext): void {
  ctx.state.pendingProposal = null;
  ctx.dom.fillBuyerConfirm.hidden = true;
  ctx.dom.fillBuyerConfirm.replaceChildren();
}

function activeClarificationsForForm(
  ctx: FakturaContext,
  proposal: FakturaDraft,
  previewPlan: FillPlan,
): ReturnType<typeof getDraftClarifications> {
  return getDraftClarifications(proposal).filter((item) => {
    if (item.key === 'buyer_register_confirm') {
      return shouldAskRegisterBuyerSuggestion(proposal, previewPlan);
    }
    if (item.key === 'buyer_candidates') {
      return !previewPlan.buyerKept && previewPlan.partyId === null;
    }
    if (item.key === 'missing_buyer') {
      return getBuyerField(ctx, 'buyer_name') === '' && ctx.dom.partySelect.value === '';
    }
    return true;
  });
}

export function showPendingBuyerSuggestion(
  ctx: FakturaContext,
  proposal: FakturaDraft,
  options?: { answeredCount?: number; totalSteps?: number; confirmedSuggestion?: RegisterBuyerSuggestion | null },
): void {
  const currentForm = formState(ctx);
  const previewPlan = planFill(proposal, currentForm, ctx.state.parties);
  const pending = activeClarificationsForForm(ctx, proposal, previewPlan);
  const current = pending[0];
  if (current === undefined) {
    clearPendingBuyerSuggestion(ctx);
    completeProposalFill(ctx, proposal, options?.confirmedSuggestion);
    return;
  }

  const answeredCount = options?.answeredCount ?? 0;
  const totalSteps = Math.max(options?.totalSteps ?? pending.length, answeredCount + pending.length);
  ctx.state.pendingProposal = proposal;
  setStatus(el('#fill-status'), '');
  ctx.dom.fillBuyerConfirm.hidden = false;

  renderDraftClarificationCard(ctx.dom.fillBuyerConfirm, current, {
    embedded: true,
    stepIndex: answeredCount,
    stepTotal: totalSteps,
    onOption: (opt) => {
      ctx.state.aiChoices.push({
        key: current.key,
        question: current.question,
        answer: opt.label,
        action: opt.id,
        kind: 'option',
      });
      if (opt.reply_text && !opt.patch) {
        const fillText = el<HTMLTextAreaElement>('#fill-text');
        const combined = buildClarificationFollowUpPrompt(fillText.value, current, opt.reply_text);
        fillText.value = combined;
        clearPendingBuyerSuggestion(ctx);
        void requestProposal(ctx);
        return;
      }
      const confirmedSugg =
        current.key === 'buyer_register_confirm' && opt.patch?.buyer_suggestion_choice === 'accept'
          ? (proposal.buyer_register_suggestion ?? options?.confirmedSuggestion ?? null)
          : (options?.confirmedSuggestion ?? null);
      const nextProposal = applyClarificationOptionToDraft(
        proposal,
        current,
        opt,
        ctx.state.parties,
      );
      showPendingBuyerSuggestion(ctx, nextProposal, {
        answeredCount: answeredCount + 1,
        totalSteps,
        confirmedSuggestion: confirmedSugg,
      });
    },
    onFreeText: (reply) => {
      ctx.state.aiChoices.push({
        key: current.key,
        question: current.question,
        answer: reply,
        action: null,
        kind: 'free_text',
      });
      const fillText = el<HTMLTextAreaElement>('#fill-text');
      const combined = buildClarificationFollowUpPrompt(fillText.value, current, reply);
      fillText.value = combined;
      clearPendingBuyerSuggestion(ctx);
      void requestProposal(ctx);
    },
    onSkipToManual:
      current.kind === 'input'
        ? () => {
            ctx.state.aiChoices.push({
              key: current.key,
              question: current.question,
              answer: null,
              action: 'skip',
              kind: 'skipped',
            });
            clearPendingBuyerSuggestion(ctx);
            completeProposalFill(ctx, { ...proposal, clarifications: [] });
          }
        : undefined,
  });
}

function readExistingLines(ctx: FakturaContext): {
  rows: HTMLDivElement[];
  lines: ExistingFormLine[];
} {
  const rows = [...ctx.dom.linesBox.querySelectorAll<HTMLDivElement>('.line')];
  const lines: ExistingFormLine[] = rows.map((row) => {
    const resolved = parseTaxSelectValue(value(row, 'tax_code'), row.dataset.incomeAccount);
    return {
      description: value(row, 'description'),
      quantity: value(row, 'quantity'),
      unit_code: value(row, 'unit_code'),
      unit_price: value(row, 'unit_price'),
      tax_code: resolved.tax_code,
      source: row.dataset.source,
    };
  });
  return { rows, lines };
}

export function completeProposalFill(
  ctx: FakturaContext,
  proposal: FakturaDraft,
  confirmedSuggestion?: RegisterBuyerSuggestion | null,
): void {
  ctx.state.lastAiProposal = proposal;
  const status = el('#fill-status');
  const formWasCollapsed = ctx.dom.fakturaFields.hidden;
  const plan = planFill(proposal, formState(ctx), ctx.state.parties);
  applyFill(ctx, plan);
  if (plan.partyId === null && confirmedSuggestion && confirmedSuggestion.country) {
    setBuyerField(ctx, 'buyer_country', confirmedSuggestion.country || 'NO');
    ctx.actions.updateBuyerContext();
  }

  // Blank rows and untouched rows from an earlier KI fill are replaced rather
  // than stacked on repeat clicks; user-typed or edited rows stay intact.
  const { rows: existingRows, lines: existingLines } = readExistingLines(ctx);
  const linePlan = planLineFill(existingLines, proposal.lines);
  if (linePlan.removeIndices.length > 0) {
    for (const idx of linePlan.removeIndices) existingRows[idx]?.remove();
  }
  for (const line of linePlan.linesToAdd) {
    const discount = line.discount_percent?.trim();
    ctx.actions.addLine({ ...line, discount_percent: discount ? discount : '0' }, 'ki');
  }
  if (linePlan.removeIndices.length > 0 || linePlan.linesToAdd.length > 0) {
    ctx.actions.renumber();
  }
  ctx.actions.recalculate();

  const filledLineCount = linePlan.linesToAdd.length;
  const filledAny =
    plan.partyId !== null || Object.keys(plan.fields).length > 0 || filledLineCount > 0;
  const said = [
    describeFill(plan, filledLineCount),
    filledAny
      ? t(
          'Kontroller alt som er merket KI. Det er du som utsteder fakturaen.',
          'Review everything marked AI. You are the one issuing the invoice.',
        )
      : '',
    ...proposal.warnings,
    filledAny && proposal.lines.length === 0
      ? t('Skriv inn linjene under «Linjer».', 'Enter the lines under "Lines".')
      : '',
  ];
  const summaryText = said.filter((part) => part !== '').join(' ');

  const built = ctx.actions.buildPayload();
  const hasBuyerName =
    getBuyerField(ctx, 'buyer_name') !== '' || ctx.dom.partySelect.value !== '';
  if (
    shouldAutoOpenCompactReview({
      formWasCollapsed,
      hasBuyerName,
      proposal,
      payloadOk: built.ok,
    }) &&
    built.ok
  ) {
    const saveTicket = ++draftAiSeq;
    setStatus(status, t('Lagrer utkast …', 'Saving draft …'), 'ok');
    void ctx.actions
      .saveDraft(built.body)
      .then((saved) => {
        if (saveTicket !== draftAiSeq) return;
        setStatus(status, '');
        ctx.actions.renderReview(saved, saved.violations, { fromKi: true });
        if (proposal.warnings.length > 0) {
          setStatus(el('#review-status'), proposal.warnings.join(' '), 'ok');
        } else {
          setStatus(el('#review-status'), '');
        }
      })
      .catch(() => {
        if (saveTicket !== draftAiSeq) return;
        revealFormFields(ctx);
        setStatus(status, summaryText, filledAny ? 'ok' : undefined);
      });
    return;
  }

  revealFormFields(ctx);
  setStatus(status, summaryText, filledAny ? 'ok' : undefined);
}

let activeFakturaThinking: LiveThinkingController | null = null;
let fakturaThinkingSlot: HTMLDivElement | null = null;
let draftAiSeq = 0;

/** Cancel any in-flight AI invoice proposal or auto-save so stale results cannot overwrite the form. */
export function invalidateDraftAi(ctx?: FakturaContext): void {
  draftAiSeq += 1;
  activeFakturaThinking?.stop();
  activeFakturaThinking = null;
  if (fakturaThinkingSlot !== null && fakturaThinkingSlot.isConnected) {
    fakturaThinkingSlot.replaceChildren();
    show(fakturaThinkingSlot, false);
  }
  if (ctx !== undefined) {
    ctx.widgets.ki.setAttachmentsDisabled('faktura-fyll', false);
    const fillBtn = document.querySelector<HTMLButtonElement>('#fill-draft');
    if (fillBtn !== null) fillBtn.disabled = false;
  }
}

function ensureFakturaThinkingSlot(status: HTMLElement): HTMLDivElement {
  if (fakturaThinkingSlot === null || !fakturaThinkingSlot.isConnected) {
    fakturaThinkingSlot = document.createElement('div');
    fakturaThinkingSlot.className = 'faktura-ki-thinking';
    fakturaThinkingSlot.hidden = true;
    status.insertAdjacentElement('beforebegin', fakturaThinkingSlot);
  }
  return fakturaThinkingSlot;
}

export async function requestProposal(
  ctx: FakturaContext,
  explicitLevel?: KiLevel,
): Promise<void> {
  const status = el('#fill-status');
  const button = el<HTMLButtonElement>('#fill-draft');
  if (button.disabled) return;
  const ticket = ++draftAiSeq;
  clearPendingBuyerSuggestion(ctx);
  if (ctx.widgets.ki.isReadingFiles('faktura-fyll')) {
    button.disabled = true;
    await ctx.widgets.ki.waitForPendingReads('faktura-fyll');
    if (ticket !== draftAiSeq) {
      button.disabled = false;
      return;
    }
  }
  const text = el<HTMLTextAreaElement>('#fill-text').value.trim();
  const attachments = ctx.widgets.ki.attachments('faktura-fyll');
  if (text === '' && attachments.length === 0) {
    button.disabled = false;
    setStatus(
      status,
      t(
        'Lim inn e-posten fra kunden, skriv noen ord om salget, eller legg ved en fil.',
        'Paste the email from the customer, write a few words about the sale, or attach a file.',
      ),
    );
    return;
  }
  const companyId = ctx.state.company.id;
  ctx.state.lastAiPromptText = text;
  button.disabled = true;
  ctx.widgets.ki.setAttachmentsDisabled('faktura-fyll', true);
  const level = explicitLevel ?? ctx.widgets.ki.level('faktura-fyll');
  setStatus(status, '');
  activeFakturaThinking?.stop();
  const slot = ensureFakturaThinkingSlot(status);
  const thinking = mountInlineThinking(slot, {
    initialLabel: t(
      'Tolker teksten og fyller ut faktura …',
      'Interpreting text and drafting invoice …',
    ),
    mode: 'pipeline',
  });
  activeFakturaThinking = thinking;
  try {
    const proposal = await draftFakturaStreaming(
      companyId,
      text,
      level,
      {
        onStatus: (st) => {
          if (ticket === draftAiSeq) thinking.pushStatus(st);
        },
        onThinking: (piece) => {
          if (ticket === draftAiSeq) thinking.appendThinking(piece);
        },
      },
      attachments,
    );
    if (ticket !== draftAiSeq || ctx.state.company.id !== companyId) {
      thinking.stop();
      return;
    }
    const done = thinking.finish();
    if (!done.hasThinking && done.steps.length === 0) {
      slot.replaceChildren();
      show(slot, false);
    }
    activeFakturaThinking = null;
    ctx.widgets.ki.answered(level, proposal.ki_level);
    const currentForm = formState(ctx);
    const effectiveProposal = shouldAutoAcceptRegisterBuyerSuggestion(proposal, currentForm)
      ? {
          ...acceptRegisterBuyerSuggestion(proposal, ctx.state.parties),
          clarifications: (proposal.clarifications ?? []).filter(
            (c) => c.key !== 'buyer_register_confirm',
          ),
        }
      : proposal;
    const previewPlan = planFill(effectiveProposal, currentForm, ctx.state.parties);
    if (activeClarificationsForForm(ctx, effectiveProposal, previewPlan).length > 0) {
      showPendingBuyerSuggestion(ctx, effectiveProposal);
      return;
    }
    completeProposalFill(ctx, effectiveProposal);
  } catch (error: unknown) {
    thinking.stop();
    if (ticket !== draftAiSeq || ctx.state.company.id !== companyId) return;
    slot.replaceChildren();
    show(slot, false);
    activeFakturaThinking = null;
    revealFormFields(ctx);
    setStatus(
      status,
      error instanceof ApiError
        ? error.message
        : t('Vi fikk ikke fylt ut fakturaen.', 'Could not fill in the invoice.'),
    );
  } finally {
    if (ticket === draftAiSeq) {
      ctx.widgets.ki.setAttachmentsDisabled('faktura-fyll', false);
      button.disabled = false;
    }
  }
}

export function bindDraftAiEvents(ctx: FakturaContext): void {
  el('#manual-entry').addEventListener('click', () => {
    invalidateDraftAi(ctx);
    clearPendingBuyerSuggestion(ctx);
    revealFormFields(ctx);
    ctx.dom.buyerSearchInput.focus();
  });

  el('#fill-draft').addEventListener('click', () => void requestProposal(ctx));

  el<HTMLTextAreaElement>('#fill-text').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      if (!el<HTMLButtonElement>('#fill-draft').disabled) {
        event.preventDefault();
        void requestProposal(ctx);
      }
    }
  });
}
