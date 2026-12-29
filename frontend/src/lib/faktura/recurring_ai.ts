/**
 * AI setup controller for «Faste fakturaer og abonnement» (/faktura/#faste).
 *
 * Powers both the top AI input bar (`#recurring-fill-card`) and handoffs arriving
 * from the front-page AI box or full `/ki/` chat. Fills every parsed field across
 * all 3 setup parts and delegates missing-field evaluation and highlighting to
 * `./recurring_ai_markers`.
 */
import {
  ApiError,
  draftRecurringFakturaStreaming,
  type KiLevel,
  type RecurringDeliveryChannel,
  type RecurringFakturaDraft,
} from '../api';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, formatPriceInput } from '../format';
import { t } from '../i18n';
import { mountInlineThinking, type LiveThinkingController } from '../kithinking';
import { normalizePdfStyle } from '../pdfstyle';
import { value } from './dom';
import { decimalSign } from './labels';
import {
  clearAllRecurringVisualMarks,
  clearFieldKi,
  evaluateRecurringMissingItems,
  formFieldInput,
  markFieldKi,
  paintRecurringMissingMarkers,
  type EvaluatedMissingItem,
  type RecurringMissingSnapshot,
} from './recurring_ai_markers';
import {
  getSelectedRecurringCustomers,
  prefillNewRecurringCustomer,
  setSelectedRecurringCustomers,
} from './recurring_customers';
import {
  openRecurringPart,
  resetRecurringForm,
  setRecurringPdfStyle,
  syncRecurringAutomationUI,
  syncRecurringDiscountUI,
  updateRecurringDisclosuresSummary,
  updateRecurringPart1Summary,
} from './recurring_form';
import {
  addRecurringLineRow,
  recalculateRecurringTotals,
  setRecurringLinesChangeHandler,
} from './recurring_lines';
import { clearRecurringPreview } from './recurring_preview';
import type { FakturaContext } from './state';

interface RecurringAiSessionState {
  active: boolean;
  bannerDismissed: boolean;
  intervalUnconfirmed: boolean;
  modeUnconfirmed: boolean;
  pendingUnregisteredCustomerName: string | null;
  warnings: string[];
}

const aiState: RecurringAiSessionState = {
  active: false,
  bannerDismissed: false,
  intervalUnconfirmed: false,
  modeUnconfirmed: false,
  pendingUnregisteredCustomerName: null,
  warnings: [],
};

let applyingAiDraft = false;
let recurringAiSeq = 0;

export function clearRecurringAiState(ctx?: FakturaContext): void {
  if (!applyingAiDraft) {
    recurringAiSeq += 1;
    activeRecurringThinking?.stop();
    activeRecurringThinking = null;
    if (recurringThinkingSlot !== null && recurringThinkingSlot.isConnected) {
      recurringThinkingSlot.replaceChildren();
      show(recurringThinkingSlot, false);
    }
    const fillBtn = document.querySelector<HTMLButtonElement>('#recurring-fill-btn');
    if (fillBtn) {
      fillBtn.disabled = false;
      fillBtn.textContent = t('Fyll ut oppsettet', 'Fill in setup');
    }
    ctx?.widgets.ki.setAttachmentsDisabled('recurring-fyll', false);
  }
  aiState.active = false;
  aiState.bannerDismissed = false;
  aiState.intervalUnconfirmed = false;
  aiState.modeUnconfirmed = false;
  aiState.pendingUnregisteredCustomerName = null;
  aiState.warnings = [];
  if (ctx) {
    clearAllRecurringVisualMarks(ctx);
    ctx.widgets.ki.clearAttachments('recurring-fyll');
  }
  const banner = document.querySelector<HTMLElement>('#recurring-ai-banner');
  if (banner) show(banner, false);
}

function readLiveSnapshot(ctx: FakturaContext): RecurringMissingSnapshot {
  const modeChecked = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
    'input[name="automation_mode"]:checked',
  );
  const automationMode: 'auto_utkast' | 'auto_send' =
    modeChecked?.value === 'auto_send' ? 'auto_send' : 'auto_utkast';
  const chVal = value(ctx.dom.recurringForm, 'delivery_channel');
  const deliveryChannel: RecurringDeliveryChannel =
    chVal === 'ehf' || chVal === 'epost' || chVal === 'ehf_og_epost' || chVal === 'ingen'
      ? chVal
      : 'auto';

  const newPanel = document.querySelector<HTMLElement>('#recurring-new-customer-panel');
  const pendingUnregistered =
    aiState.pendingUnregisteredCustomerName !== null && newPanel !== null && !newPanel.hidden
      ? aiState.pendingUnregisteredCustomerName
      : null;

  const lines = [...ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')].map(
    (tr) => {
      const vatSelect = tr.querySelector<HTMLSelectElement>('select[name="tax_code"]');
      return {
        description: value(tr, 'description'),
        unitPrice: value(tr, 'unit_price'),
        taxCode: vatSelect ? vatSelect.value : undefined,
        taxNeedsClarification: vatSelect?.dataset.clarify === 'true',
      };
    },
  );

  return {
    title: value(ctx.dom.recurringForm, 'title'),
    intervalUnconfirmed: aiState.intervalUnconfirmed,
    nextIssueDate: value(ctx.dom.recurringForm, 'next_issue_date'),
    modeUnconfirmed: aiState.modeUnconfirmed,
    automationMode,
    deliveryChannel,
    customers: getSelectedRecurringCustomers(),
    pendingUnregisteredCustomerName: pendingUnregistered,
    lines,
  };
}

export function refreshRecurringAiMissingState(ctx: FakturaContext): EvaluatedMissingItem[] {
  if (!aiState.active) return [];
  const items = evaluateRecurringMissingItems(readLiveSnapshot(ctx));
  paintRecurringMissingMarkers(ctx, items, aiState.warnings, aiState.bannerDismissed);
  return items;
}

export function applyRecurringAiDraft(
  ctx: FakturaContext,
  draft: RecurringFakturaDraft,
  options?: { promptText?: string },
): void {
  if (!ctx.state.mayWrite) return;
  applyingAiDraft = true;
  try {
    clearRecurringPreview();
    resetRecurringForm(ctx);
    show(el('#recurring-form-card'), true);
    const fillCard = document.querySelector<HTMLDetailsElement>('#recurring-fill-card');
    if (fillCard) {
      show(fillCard, ctx.state.kiOffered);
      fillCard.open = false;
    }

    if (options?.promptText) {
      const fillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
      if (fillText && fillText.value.trim() === '') {
        fillText.value = options.promptText;
      }
    }

    const setFieldVal = (name: string, val: string): void => {
      const node = formFieldInput(ctx, name);
      if (!node) return;
      node.value = val;
      markFieldKi(ctx, name);
    };

    // Part 1: Plan og utsending
    if (draft.title) setFieldVal('title', draft.title);
    if (draft.interval) setFieldVal('interval', draft.interval);
    if (draft.next_issue_date) {
      setFieldVal('next_issue_date', draft.next_issue_date);
    } else {
      const nextInput = formFieldInput<HTMLInputElement>(ctx, 'next_issue_date');
      if (nextInput) nextInput.value = '';
    }
    if (draft.end_date) setFieldVal('end_date', draft.end_date);

    if (draft.automation_mode === 'auto_send' || draft.automation_mode === 'auto_utkast') {
      const radio = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
        `input[name="automation_mode"][value="${draft.automation_mode}"]`,
      );
      if (radio) radio.checked = true;
    }
    if (draft.delivery_channel) setFieldVal('delivery_channel', draft.delivery_channel);
    if (draft.bcc_email) {
      setFieldVal('bcc_email', draft.bcc_email);
      el<HTMLDetailsElement>('#recurring-email-custom-details').open = true;
    }
    if (draft.email_subject) {
      setFieldVal('email_subject', draft.email_subject);
      el<HTMLDetailsElement>('#recurring-email-custom-details').open = true;
    }
    if (draft.email_message) {
      setFieldVal('email_message', draft.email_message);
      el<HTMLDetailsElement>('#recurring-email-custom-details').open = true;
    }
    if (draft.include_share_link !== null) {
      const shareCheck = formFieldInput<HTMLInputElement>(ctx, 'include_share_link');
      if (shareCheck) shareCheck.checked = draft.include_share_link;
    }

    // Part 2: Kunder
    const matchedCustomers = draft.customers
      .filter((c): c is typeof c & { party_id: number } => c.party_id !== null)
      .map((c) => {
        const party = ctx.state.parties.find((p) => p.id === c.party_id);
        return {
          partyId: c.party_id,
          name: party?.name ?? c.name ?? `#${c.party_id}`,
          orgnr: party?.orgnr ?? c.orgnr ?? null,
          recipientEmail: c.recipient_email ?? '',
        };
      });
    setSelectedRecurringCustomers(ctx, matchedCustomers);

    const firstUnregistered = draft.customers.find(
      (c) => c.party_id === null && c.name !== null && c.name.trim() !== '',
    );
    if (firstUnregistered && firstUnregistered.name) {
      prefillNewRecurringCustomer({
        name: firstUnregistered.name,
        orgnr: firstUnregistered.orgnr,
        email: firstUnregistered.recipient_email,
        addressLine: firstUnregistered.address_line,
        postalCode: firstUnregistered.postal_code,
        city: firstUnregistered.city,
      });
    }

    // Part 3: Fakturaoppsett
    if (draft.note) {
      setFieldVal('note', draft.note);
      const noteDetails = document.querySelector<HTMLDetailsElement>('#recurring-note-details');
      if (noteDetails) noteDetails.open = true;
    }
    if (draft.payment_terms_days !== null) {
      setFieldVal('payment_terms_days', String(draft.payment_terms_days));
    }
    if (draft.currency_code) setFieldVal('currency_code', draft.currency_code);
    if (draft.language) setFieldVal('language', draft.language);
    if (draft.delivery_place) setFieldVal('delivery_place', draft.delivery_place);
    if (draft.buyer_reference) setFieldVal('buyer_reference', draft.buyer_reference);
    if (draft.order_reference) setFieldVal('order_reference', draft.order_reference);
    if (draft.project_reference) setFieldVal('project_reference', draft.project_reference);

    if (draft.document_discount_percent && decimalSign(draft.document_discount_percent) > 0) {
      setFieldVal('document_discount_mode', 'percent');
      setFieldVal('document_discount_value', formatDecimalInput(draft.document_discount_percent));
    } else if (draft.document_discount_amount && decimalSign(draft.document_discount_amount) > 0) {
      setFieldVal('document_discount_mode', 'amount');
      setFieldVal('document_discount_value', formatPriceInput(draft.document_discount_amount));
    }

    if (draft.reverse_charge !== null) {
      const rcCheck = formFieldInput<HTMLInputElement>(ctx, 'reverse_charge');
      if (rcCheck) rcCheck.checked = draft.reverse_charge;
    }
    if (draft.payment_reference_auto !== null) {
      const kidCheck = formFieldInput<HTMLInputElement>(ctx, 'payment_reference_auto');
      if (kidCheck) kidCheck.checked = draft.payment_reference_auto;
    }
    if (draft.pdf_style) {
      setRecurringPdfStyle(ctx, normalizePdfStyle(draft.pdf_style));
    }

    ctx.dom.recurringLinesBody.replaceChildren();
    if (draft.lines.length > 0) {
      for (const line of draft.lines) {
        addRecurringLineRow(
          ctx,
          {
            description: line.description,
            quantity: line.quantity,
            unit_code: line.unit_code,
            unit_price: line.unit_price ?? '',
            tax_code: line.tax_code,
            tax_clarification_reason: line.tax_clarification_reason ?? null,
            discount_percent: line.discount_percent,
          },
          { source: 'ki' },
        );
      }
    } else {
      addRecurringLineRow(ctx);
    }

    aiState.active = true;
    aiState.bannerDismissed = false;
    aiState.intervalUnconfirmed = draft.interval === null;
    aiState.modeUnconfirmed = draft.automation_mode === null;
    aiState.pendingUnregisteredCustomerName = firstUnregistered?.name ?? null;
    aiState.warnings = [...draft.warnings];

    ctx.widgets.syncRecurringSpellcheck();
    syncRecurringAutomationUI(ctx);
    syncRecurringDiscountUI(ctx);
    updateRecurringDisclosuresSummary(ctx);
    recalculateRecurringTotals(ctx);
    updateRecurringPart1Summary(ctx);
  } finally {
    applyingAiDraft = false;
  }

  const missing = refreshRecurringAiMissingState(ctx);
  const firstRequired = missing.find((m) => m.required) ?? missing[0];
  openRecurringPart(firstRequired ? firstRequired.part : 1);
  el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

let activeRecurringThinking: LiveThinkingController | null = null;
let recurringThinkingSlot: HTMLDivElement | null = null;

function ensureRecurringThinkingSlot(status: HTMLElement): HTMLDivElement {
  if (recurringThinkingSlot === null || !recurringThinkingSlot.isConnected) {
    recurringThinkingSlot = document.createElement('div');
    recurringThinkingSlot.className = 'faktura-ki-thinking';
    recurringThinkingSlot.hidden = true;
    status.insertAdjacentElement('beforebegin', recurringThinkingSlot);
  }
  return recurringThinkingSlot;
}

export async function requestRecurringAiProposal(
  ctx: FakturaContext,
  explicitLevel?: KiLevel,
): Promise<void> {
  if (!ctx.state.kiOffered) return;
  const fillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
  const fillBtn = document.querySelector<HTMLButtonElement>('#recurring-fill-btn');
  const fillStatus = document.querySelector<HTMLElement>('#recurring-fill-status');
  if (!fillText || !fillBtn || !fillStatus || fillBtn.disabled) return;
  const ticket = ++recurringAiSeq;
  const companyId = ctx.state.company.id;

  if (ctx.widgets.ki.isReadingFiles('recurring-fyll')) {
    fillBtn.disabled = true;
    fillBtn.textContent = t('Leser fil …', 'Reading file …');
    await ctx.widgets.ki.waitForPendingReads('recurring-fyll');
    if (ticket !== recurringAiSeq || ctx.state.company.id !== companyId) {
      fillBtn.disabled = false;
      fillBtn.textContent = t('Fyll ut oppsettet', 'Fill in setup');
      return;
    }
  }

  const text = fillText.value.trim();
  const attachments = ctx.widgets.ki.attachments('recurring-fyll');
  if (!text && attachments.length === 0) {
    fillBtn.disabled = false;
    fillBtn.textContent = t('Fyll ut oppsettet', 'Fill in setup');
    setStatus(
      fillStatus,
      t(
        'Skriv hva den faste fakturaen skal inneholde først, eller legg ved en fil.',
        'Describe what the recurring invoice should contain first, or attach a file.',
      ),
    );
    fillText.focus();
    return;
  }

  const chosenLevel = explicitLevel ?? ctx.widgets.ki.level('recurring-fyll');
  fillBtn.disabled = true;
  ctx.widgets.ki.setAttachmentsDisabled('recurring-fyll', true);
  fillBtn.textContent = t('Fyller ut …', 'Filling in …');
  setStatus(fillStatus, '');
  activeRecurringThinking?.stop();
  const slot = ensureRecurringThinkingSlot(fillStatus);
  const thinking = mountInlineThinking(slot, {
    initialLabel: t(
      'Leser kunderegister og bygger fast faktura …',
      'Checking customers and building recurring invoice …',
    ),
    mode: 'pipeline',
  });
  activeRecurringThinking = thinking;
  try {
    const proposal = await draftRecurringFakturaStreaming(
      companyId,
      text,
      chosenLevel,
      {
        onStatus: (st) => {
          if (ticket === recurringAiSeq) thinking.pushStatus(st);
        },
        onThinking: (piece) => {
          if (ticket === recurringAiSeq) thinking.appendThinking(piece);
        },
      },
      attachments,
    );
    if (ticket !== recurringAiSeq || ctx.state.company.id !== companyId) {
      thinking.stop();
      return;
    }
    const done = thinking.finish();
    if (!done.hasThinking && done.steps.length === 0) {
      slot.replaceChildren();
      show(slot, false);
    }
    activeRecurringThinking = null;
    ctx.widgets.ki.answered(chosenLevel, proposal.ki_level);
    applyRecurringAiDraft(ctx, proposal, { promptText: text });
    if (proposal.filled_fields.length === 0 && proposal.warnings.length > 0) {
      setStatus(fillStatus, proposal.warnings[0]);
    }
  } catch (error: unknown) {
    thinking.stop();
    if (ticket !== recurringAiSeq || ctx.state.company.id !== companyId) return;
    slot.replaceChildren();
    show(slot, false);
    activeRecurringThinking = null;
    setStatus(
      fillStatus,
      error instanceof ApiError
        ? error.message
        : t(
            'Kunne ikke fylle ut oppsettet med KI nå. Prøv igjen eller fyll ut for hånd.',
            'Could not fill in the setup with AI right now. Try again or fill in manually.',
          ),
    );
  } finally {
    if (ticket === recurringAiSeq) {
      ctx.widgets.ki.setAttachmentsDisabled('recurring-fyll', false);
      fillBtn.disabled = false;
      fillBtn.textContent = t('Fyll ut oppsettet', 'Fill in setup');
    }
  }
}

export function notifyRecurringCustomersUpdated(ctx: FakturaContext): void {
  if (applyingAiDraft || !aiState.active) return;
  const newPanel = document.querySelector<HTMLElement>('#recurring-new-customer-panel');
  if (!newPanel || newPanel.hidden) {
    aiState.pendingUnregisteredCustomerName = null;
  }
  refreshRecurringAiMissingState(ctx);
}

export function bindRecurringAiEvents(ctx: FakturaContext): void {
  const fillBtn = document.querySelector<HTMLButtonElement>('#recurring-fill-btn');
  const fillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
  const dismissBtn = document.querySelector<HTMLButtonElement>('#recurring-ai-banner-dismiss');

  fillBtn?.addEventListener('click', () => {
    void requestRecurringAiProposal(ctx);
  });
  fillText?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      if (fillBtn && !fillBtn.disabled) {
        event.preventDefault();
        void requestRecurringAiProposal(ctx);
      }
    }
  });
  dismissBtn?.addEventListener('click', () => {
    aiState.bannerDismissed = true;
    const banner = document.querySelector<HTMLElement>('#recurring-ai-banner');
    if (banner) show(banner, false);
  });

  const handleFormEdit = (event: Event): void => {
    if (applyingAiDraft) return;
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    clearFieldKi(target);
    if (!aiState.active) return;
    const name = target.getAttribute('name');
    if (name === 'interval') aiState.intervalUnconfirmed = false;
    if (name === 'automation_mode') aiState.modeUnconfirmed = false;
    refreshRecurringAiMissingState(ctx);
  };
  ctx.dom.recurringForm.addEventListener('input', handleFormEdit);
  ctx.dom.recurringForm.addEventListener('change', handleFormEdit);

  for (const label of ctx.dom.recurringForm.querySelectorAll<HTMLElement>('.rec-mode-option')) {
    label.addEventListener('click', () => {
      if (applyingAiDraft || !aiState.active || !aiState.modeUnconfirmed) return;
      aiState.modeUnconfirmed = false;
      refreshRecurringAiMissingState(ctx);
    });
  }

  setRecurringLinesChangeHandler(() => {
    if (!applyingAiDraft && aiState.active) {
      refreshRecurringAiMissingState(ctx);
    }
  });
}
