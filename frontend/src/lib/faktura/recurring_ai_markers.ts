/**
 * Pure missing-field evaluator and DOM visual marker helpers for recurring
 * invoice AI prefill on `/faktura/#faste`.
 */
import type { RecurringDeliveryChannel } from '../api';
import { show } from '../dom';
import { LANG_EVENT, t } from '../i18n';
import { parseScaledBigInt } from './decimal_math';
import { openRecurringPart, type RecurringSetupPart } from './recurring_form';
import { channelUsesEmail } from './recurring_helpers';
import { getTargetRecurringLineDesc } from './recurring_lines';
import type { FakturaContext } from './state';

export interface RecurringMissingSnapshot {
  title: string;
  intervalUnconfirmed: boolean;
  nextIssueDate: string;
  modeUnconfirmed: boolean;
  automationMode: 'auto_utkast' | 'auto_send';
  deliveryChannel: RecurringDeliveryChannel;
  customers: readonly { partyId: number; name: string; recipientEmail: string }[];
  pendingUnregisteredCustomerName: string | null;
  lines: readonly {
    description: string;
    unitPrice: string;
    taxCode?: string;
    taxNeedsClarification?: boolean;
  }[];
}

export interface EvaluatedMissingItem {
  key:
    | 'title'
    | 'interval'
    | 'next_issue_date'
    | 'automation_mode'
    | 'customers'
    | 'customer_unregistered'
    | 'recipient_email'
    | 'lines'
    | 'line_description'
    | 'line_price'
    | 'line_vat';
  part: RecurringSetupPart;
  label: string;
  required: boolean;
  lineIndex?: number;
  partyId?: number;
}

function parsePositivePrice(raw: string): boolean {
  const scaled = parseScaledBigInt(raw, 4);
  return scaled !== null && scaled > 0n;
}

/** Pure evaluator computing all fields that are still missing or unconfirmed. */
export function evaluateRecurringMissingItems(
  snap: RecurringMissingSnapshot,
): EvaluatedMissingItem[] {
  const items: EvaluatedMissingItem[] = [];

  if (snap.title.trim() === '') {
    items.push({
      key: 'title',
      part: 1,
      label: t('Navn på oppsettet', 'Setup name'),
      required: true,
    });
  }
  if (snap.intervalUnconfirmed) {
    items.push({
      key: 'interval',
      part: 1,
      label: t('Intervall', 'Interval'),
      required: true,
    });
  }
  if (snap.nextIssueDate.trim() === '') {
    items.push({
      key: 'next_issue_date',
      part: 1,
      label: t('Neste fakturadato', 'Next invoice date'),
      required: true,
    });
  }
  if (snap.modeUnconfirmed) {
    items.push({
      key: 'automation_mode',
      part: 1,
      label: t('Utsending', 'Delivery mode'),
      required: false,
    });
  }

  if (snap.pendingUnregisteredCustomerName !== null) {
    items.push({
      key: 'customer_unregistered',
      part: 2,
      label: t(
        `Lagre ny kunde (${snap.pendingUnregisteredCustomerName})`,
        `Save new customer (${snap.pendingUnregisteredCustomerName})`,
      ),
      required: true,
    });
  } else if (snap.customers.length === 0) {
    items.push({
      key: 'customers',
      part: 2,
      label: t('Kunde', 'Customer'),
      required: true,
    });
  }

  if (snap.automationMode === 'auto_send' && channelUsesEmail(snap.deliveryChannel)) {
    for (const cust of snap.customers) {
      if (cust.recipientEmail.trim() === '') {
        items.push({
          key: 'recipient_email',
          part: 2,
          label: t(`E-post til ${cust.name}`, `Email for ${cust.name}`),
          required: true,
          partyId: cust.partyId,
        });
      }
    }
  }

  if (snap.lines.length === 0) {
    items.push({
      key: 'lines',
      part: 3,
      label: t('Fakturalinjer', 'Invoice lines'),
      required: true,
    });
  } else {
    snap.lines.forEach((line, idx) => {
      const multi = snap.lines.length > 1;
      if (line.description.trim() === '') {
        items.push({
          key: 'line_description',
          part: 3,
          label: multi
            ? t(`Beskrivelse (linje ${idx + 1})`, `Description (line ${idx + 1})`)
            : t('Linjebeskrivelse', 'Line description'),
          required: true,
          lineIndex: idx,
        });
      }
      if (!parsePositivePrice(line.unitPrice)) {
        items.push({
          key: 'line_price',
          part: 3,
          label: multi
            ? t(`Pris eks. mva (linje ${idx + 1})`, `Price excl. VAT (line ${idx + 1})`)
            : t('Pris eks. mva', 'Price excl. VAT'),
          required: true,
          lineIndex: idx,
        });
      }
      if (line.taxCode === '') {
        items.push({
          key: 'line_vat',
          part: 3,
          label: multi
            ? t(`MVA-kode (linje ${idx + 1})`, `VAT code (line ${idx + 1})`)
            : t('MVA-kode', 'VAT code'),
          required: true,
          lineIndex: idx,
        });
      } else if (line.taxNeedsClarification) {
        items.push({
          key: 'line_vat',
          part: 3,
          label: multi
            ? t(`Avklar mva (linje ${idx + 1})`, `Clarify VAT (line ${idx + 1})`)
            : t('Avklar mva', 'Clarify VAT'),
          required: false,
          lineIndex: idx,
        });
      }
    });
  }

  return items;
}

/** Compact badge label for a collapsed accordion header when items in that part are missing. */
export function summarizePartMissingBadge(
  items: readonly EvaluatedMissingItem[],
  part: RecurringSetupPart,
): string | null {
  const partItems = items.filter((item) => item.part === part);
  if (partItems.length === 0) return null;
  const requiredItems = partItems.filter((item) => item.required);
  if (requiredItems.length === 0) {
    if (partItems.every((item) => item.key === 'line_vat')) {
      return t('Avklar mva', 'Clarify VAT');
    }
    return t('Sjekk utsending', 'Check delivery');
  }
  if (requiredItems.length === 1) {
    const only = requiredItems[0];
    if (only.key === 'title') return t('Mangler navn', 'Missing name');
    if (only.key === 'interval') return t('Mangler intervall', 'Missing interval');
    if (only.key === 'next_issue_date') return t('Mangler dato', 'Missing date');
    if (only.key === 'customers' || only.key === 'customer_unregistered') {
      return t('Mangler kunde', 'Missing customer');
    }
    if (only.key === 'recipient_email') return t('Mangler e-post', 'Missing email');
    if (only.key === 'line_price') return t('Mangler pris', 'Missing price');
    if (only.key === 'line_description') return t('Mangler beskrivelse', 'Missing description');
    if (only.key === 'line_vat') return t('Avklar mva', 'Clarify VAT');
    return t('Mangler linjer', 'Missing lines');
  }
  if (requiredItems.every((item) => item.key === 'line_vat')) {
    return t('Avklar mva', 'Clarify VAT');
  }
  return t(`${requiredItems.length} felt mangler`, `${requiredItems.length} fields missing`);
}

export function formFieldInput<
  T extends HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
>(ctx: FakturaContext, name: string): T | null {
  return ctx.dom.recurringForm.querySelector<T>(`[name="${name}"]`);
}

const boundMarkerForms = new WeakSet<HTMLFormElement>();

function ensureRecurringMarkerLangSync(form: HTMLFormElement): void {
  if (boundMarkerForms.has(form)) return;
  boundMarkerForms.add(form);
  document.addEventListener(LANG_EVENT, () => {
    for (const node of form.querySelectorAll<HTMLElement>('[data-source-tag]')) {
      node.dataset.sourceTag = t('KI', 'AI');
    }
    for (const node of form.querySelectorAll<HTMLElement>('[data-missing-tag]')) {
      const tagKey = node.dataset.missingTagKey;
      if (tagKey === 'check') node.dataset.missingTag = t('Sjekk', 'Review');
      else node.dataset.missingTag = t('Mangler', 'Missing');
    }
  });
}

export function markFieldKi(ctx: FakturaContext, name: string): void {
  ensureRecurringMarkerLangSync(ctx.dom.recurringForm);
  const field = formFieldInput(ctx, name)?.closest<HTMLElement>('.field');
  if (!field) return;
  field.dataset.source = 'ki';
  const labelNode = field.querySelector<HTMLElement>(
    ':scope > span:first-child, :scope > label.field-inline-label',
  );
  if (labelNode) labelNode.dataset.sourceTag = t('KI', 'AI');
}

export function clearFieldKi(node: Element): void {
  const field = node.closest<HTMLElement>('.field');
  if (field?.dataset.source === 'ki') {
    delete field.dataset.source;
    const labelNode = field.querySelector<HTMLElement>(
      ':scope > span:first-child, :scope > label.field-inline-label',
    );
    if (labelNode) delete labelNode.dataset.sourceTag;
  }
}

export function setFieldMissing(
  ctx: FakturaContext,
  name: string,
  missing: boolean,
  tagText?: string,
  tagKey: 'missing' | 'check' = 'missing',
): void {
  ensureRecurringMarkerLangSync(ctx.dom.recurringForm);
  const field = formFieldInput(ctx, name)?.closest<HTMLElement>('.field');
  if (!field) return;
  const labelNode = field.querySelector<HTMLElement>(
    ':scope > span:first-child, :scope > label.field-inline-label',
  );
  if (missing) {
    field.dataset.missing = 'true';
    if (labelNode) {
      labelNode.dataset.missingTag = tagText ?? t('Mangler', 'Missing');
      labelNode.dataset.missingTagKey = tagKey;
    }
  } else {
    delete field.dataset.missing;
    if (labelNode) {
      delete labelNode.dataset.missingTag;
      delete labelNode.dataset.missingTagKey;
    }
  }
}

export function clearAllRecurringVisualMarks(ctx: FakturaContext): void {
  for (const field of ctx.dom.recurringForm.querySelectorAll<HTMLElement>(
    '.field[data-source="ki"], .field[data-missing="true"]',
  )) {
    delete field.dataset.source;
    delete field.dataset.missing;
    const labelNode = field.querySelector<HTMLElement>(
      ':scope > span:first-child, :scope > label.field-inline-label',
    );
    if (labelNode) {
      delete labelNode.dataset.sourceTag;
      delete labelNode.dataset.missingTag;
    }
  }
  const fieldset = document.querySelector<HTMLElement>('#recurring-mode-fieldset');
  if (fieldset) {
    delete fieldset.dataset.missing;
    delete fieldset.dataset.check;
  }
  const modeTag = document.querySelector<HTMLElement>('#recurring-mode-tag');
  if (modeTag) {
    modeTag.textContent = '';
    show(modeTag, false);
  }
  const emptyCust = document.querySelector<HTMLElement>('#recurring-selected-empty');
  if (emptyCust) delete emptyCust.dataset.missing;
  const newCustPanel = document.querySelector<HTMLElement>('#recurring-new-customer-panel');
  if (newCustPanel) delete newCustPanel.dataset.missing;

  for (const fieldEl of ctx.dom.recurringLinesBody.querySelectorAll<HTMLElement>(
    'input[data-missing="true"], select[data-missing="true"]',
  )) {
    delete fieldEl.dataset.missing;
  }
  for (const hint of ctx.dom.recurringLinesBody.querySelectorAll<HTMLElement>(
    '.rec-line-missing-hint',
  )) {
    hint.remove();
  }
  for (const emailInp of document.querySelectorAll<HTMLInputElement>(
    '.rec-cust-email-input[data-missing="true"]',
  )) {
    delete emailInp.dataset.missing;
  }
  for (const emailTag of document.querySelectorAll<HTMLElement>('.rec-cust-email-missing')) {
    emailTag.remove();
  }
  for (const part of [1, 2, 3] as const) {
    const partEl = document.querySelector<HTMLDetailsElement>(`#recurring-part-${part}`);
    if (partEl) delete partEl.dataset.missing;
    const badge = document.querySelector<HTMLElement>(`#recurring-part-${part}-missing`);
    if (badge) {
      badge.textContent = '';
      show(badge, false);
    }
  }
}

export function focusMissingRecurringItem(ctx: FakturaContext, item: EvaluatedMissingItem): void {
  openRecurringPart(item.part);
  const partEl = document.querySelector<HTMLDetailsElement>(`#recurring-part-${item.part}`);
  partEl?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  if (item.key === 'title') {
    formFieldInput(ctx, 'title')?.focus();
  } else if (item.key === 'interval') {
    formFieldInput(ctx, 'interval')?.focus();
  } else if (item.key === 'next_issue_date') {
    formFieldInput(ctx, 'next_issue_date')?.focus();
  } else if (item.key === 'automation_mode') {
    ctx.dom.recurringForm.querySelector<HTMLInputElement>('input[name="automation_mode"]')?.focus();
  } else if (item.key === 'customer_unregistered') {
    document.querySelector<HTMLInputElement>('#recurring-new-cust-name')?.focus();
  } else if (item.key === 'customers') {
    if (ctx.state.parties.length > 0) ctx.dom.recurringPartySelect.focus();
    else document.querySelector<HTMLButtonElement>('#recurring-new-customer-toggle')?.focus();
  } else if (item.key === 'recipient_email' && item.partyId !== undefined) {
    document.querySelector<HTMLInputElement>(`#rec-cust-email-${item.partyId}`)?.focus();
  } else if (item.key === 'lines') {
    getTargetRecurringLineDesc(ctx)?.focus();
  } else if (
    (item.key === 'line_description' || item.key === 'line_price' || item.key === 'line_vat') &&
    item.lineIndex !== undefined
  ) {
    const tr = ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')[item.lineIndex];
    const targetName =
      item.key === 'line_description'
        ? 'description'
        : item.key === 'line_price'
          ? 'unit_price'
          : 'tax_code';
    tr?.querySelector<HTMLInputElement | HTMLSelectElement>(`[name="${targetName}"]`)?.focus();
  }
}

export function paintRecurringMissingMarkers(
  ctx: FakturaContext,
  items: readonly EvaluatedMissingItem[],
  warnings: readonly string[],
  bannerDismissed: boolean,
): void {
  const missingKeys = new Set(items.map((item) => item.key));

  // Part 1 field marks
  setFieldMissing(ctx, 'title', missingKeys.has('title'), t('Mangler', 'Missing'), 'missing');
  setFieldMissing(ctx, 'interval', missingKeys.has('interval'), t('Sjekk', 'Review'), 'check');
  setFieldMissing(
    ctx,
    'next_issue_date',
    missingKeys.has('next_issue_date'),
    t('Mangler', 'Missing'),
    'missing',
  );

  const fieldset = document.querySelector<HTMLElement>('#recurring-mode-fieldset');
  const modeTag = document.querySelector<HTMLElement>('#recurring-mode-tag');
  if (fieldset && modeTag) {
    if (missingKeys.has('automation_mode')) {
      fieldset.dataset.check = 'true';
      modeTag.textContent = t('Ikke oppgitt – bekreft valg', 'Not stated – confirm choice');
      show(modeTag, true);
    } else {
      delete fieldset.dataset.check;
      modeTag.textContent = '';
      show(modeTag, false);
    }
  }

  // Part 2 marks
  const emptyCust = document.querySelector<HTMLElement>('#recurring-selected-empty');
  if (emptyCust) {
    if (missingKeys.has('customers')) emptyCust.dataset.missing = 'true';
    else delete emptyCust.dataset.missing;
  }
  const newCustPanel = document.querySelector<HTMLElement>('#recurring-new-customer-panel');
  if (newCustPanel) {
    if (missingKeys.has('customer_unregistered')) newCustPanel.dataset.missing = 'true';
    else delete newCustPanel.dataset.missing;
  }

  // Per-customer missing email marks
  const missingEmailPartyIds = new Set(
    items.filter((i) => i.key === 'recipient_email' && i.partyId !== undefined).map((i) => i.partyId),
  );
  for (const emailTag of document.querySelectorAll<HTMLElement>('.rec-cust-email-missing')) {
    emailTag.remove();
  }
  for (const emailInput of document.querySelectorAll<HTMLInputElement>('.rec-cust-email-input')) {
    const pid = Number(emailInput.id.replace('rec-cust-email-', ''));
    const isMissing = Number.isFinite(pid) && missingEmailPartyIds.has(pid);
    if (isMissing) {
      emailInput.dataset.missing = 'true';
      const label = emailInput.previousElementSibling;
      if (label instanceof HTMLLabelElement) {
        const tag = document.createElement('span');
        tag.className = 'rec-cust-email-missing';
        tag.textContent = t('Mangler e-post', 'Missing email');
        label.append(tag);
      }
    } else {
      delete emailInput.dataset.missing;
    }
  }

  // Part 3 line marks
  for (const hint of ctx.dom.recurringLinesBody.querySelectorAll<HTMLElement>(
    '.rec-line-missing-hint',
  )) {
    hint.remove();
  }
  const rows = [...ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')];
  const missingDescRows = new Set(
    items
      .filter((i) => i.key === 'line_description' && i.lineIndex !== undefined)
      .map((i) => i.lineIndex),
  );
  const missingPriceRows = new Set(
    items.filter((i) => i.key === 'line_price' && i.lineIndex !== undefined).map((i) => i.lineIndex),
  );
  const missingVatRows = new Set(
    items.filter((i) => i.key === 'line_vat' && i.lineIndex !== undefined).map((i) => i.lineIndex),
  );
  rows.forEach((tr, idx) => {
    const descInput = tr.querySelector<HTMLInputElement>('input[name="description"]');
    if (descInput) {
      if (missingDescRows.has(idx)) {
        descInput.dataset.missing = 'true';
        const hint = document.createElement('span');
        hint.className = 'rec-line-missing-hint';
        hint.textContent = t('Mangler beskrivelse', 'Missing description');
        descInput.parentElement?.append(hint);
      } else {
        delete descInput.dataset.missing;
      }
    }
    const priceInput = tr.querySelector<HTMLInputElement>('input[name="unit_price"]');
    if (priceInput) {
      if (missingPriceRows.has(idx)) {
        priceInput.dataset.missing = 'true';
        const hint = document.createElement('span');
        hint.className = 'rec-line-missing-hint';
        hint.textContent = t('Mangler pris', 'Missing price');
        priceInput.parentElement?.append(hint);
      } else {
        delete priceInput.dataset.missing;
      }
    }
    const vatSelect = tr.querySelector<HTMLSelectElement>('select[name="tax_code"]');
    if (vatSelect) {
      if (missingVatRows.has(idx)) {
        vatSelect.dataset.missing = 'true';
        const hint = document.createElement('span');
        hint.className = 'rec-line-missing-hint';
        hint.textContent = t('Avklar mva', 'Clarify VAT');
        vatSelect.parentElement?.append(hint);
      } else {
        delete vatSelect.dataset.missing;
      }
    }
  });

  // Per-part accordion header missing pills
  for (const part of [1, 2, 3] as const) {
    const partEl = document.querySelector<HTMLDetailsElement>(`#recurring-part-${part}`);
    const badge = document.querySelector<HTMLElement>(`#recurring-part-${part}-missing`);
    const label = summarizePartMissingBadge(items, part);
    if (badge) {
      badge.textContent = label ?? '';
      show(badge, label !== null);
    }
    if (partEl) {
      if (label !== null) {
        partEl.dataset.missing = 'true';
        delete partEl.dataset.done;
      } else {
        delete partEl.dataset.missing;
      }
    }
  }

  // Top summary banner inside the form card
  const banner = document.querySelector<HTMLElement>('#recurring-ai-banner');
  const titleEl = document.querySelector<HTMLElement>('#recurring-ai-banner-title');
  const leadEl = document.querySelector<HTMLElement>('#recurring-ai-banner-lead');
  const chipsEl = document.querySelector<HTMLElement>('#recurring-ai-missing-chips');
  const warnEl = document.querySelector<HTMLUListElement>('#recurring-ai-warnings');
  if (banner && titleEl && leadEl && chipsEl && warnEl) {
    const requiredMissing = items.filter((item) => item.required);
    if (items.length === 0) {
      banner.dataset.tone = 'ready';
      titleEl.textContent = t('KI fylte ut oppsettet', 'AI filled in the setup');
      leadEl.textContent = t(
        'Alle påkrevde felt er fylt ut. Se over oppsettet eller forhåndsvis fakturaen før du lagrer.',
        'All required fields are filled in. Review the setup or preview the invoice before saving.',
      );
      chipsEl.replaceChildren();
      show(chipsEl, false);
    } else {
      delete banner.dataset.tone;
      const onlyVatClarify = items.every((item) => item.key === 'line_vat');
      const onlyModeCheck = items.every((item) => item.key === 'automation_mode');
      titleEl.textContent = onlyVatClarify
        ? t(
            'KI fylte ut oppsettet – avklar mva-kode',
            'AI filled in the setup – clarify VAT code',
          )
        : requiredMissing.length > 0
          ? t(
              'KI fylte ut oppsettet – noen felt mangler',
              'AI filled in the setup – some fields are missing',
            )
          : onlyModeCheck
            ? t(
                'KI fylte ut oppsettet – sjekk utsending',
                'AI filled in the setup – check delivery mode',
              )
            : t(
                'KI fylte ut oppsettet – sjekk detaljene under',
                'AI filled in the setup – check the details below',
              );
      leadEl.textContent = onlyVatClarify
        ? t(
            'Vi tvang ikke et mva-valg mot teksten din. Velg riktig mva-kode på de merkede linjene:',
            'We did not force a VAT choice against your text. Choose the right VAT code on the highlighted lines:',
          )
        : requiredMissing.length > 0
          ? t(
              'Feltene under ble ikke oppgitt eller trenger avklaring, og er merket i skjemaet. Klikk på et felt for å hoppe rett dit:',
              'The fields below were not stated or need clarification, and are highlighted in the form. Click any field to jump straight to it:',
            )
          : onlyModeCheck
            ? t(
                'Alle påkrevde felt er fylt ut. Bekreft hvordan fakturaen skal sendes ut:',
                'All required fields are filled in. Confirm how the invoice should be delivered:',
              )
            : t(
                'Alle påkrevde felt er fylt ut. Se over de merkede valgene under før du lagrer:',
                'All required fields are filled in. Review the highlighted choices below before saving:',
              );
      chipsEl.replaceChildren();
      for (const item of items) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'rec-missing-jump';
        btn.textContent =
          item.key === 'line_vat'
            ? t(`Avklar: ${item.label}`, `Clarify: ${item.label}`)
            : item.required
              ? t(`Mangler: ${item.label}`, `Missing: ${item.label}`)
              : t(`Sjekk: ${item.label}`, `Check: ${item.label}`);
        btn.addEventListener('click', () => focusMissingRecurringItem(ctx, item));
        chipsEl.append(btn);
      }
      show(chipsEl, true);
    }

    warnEl.replaceChildren();
    for (const warning of warnings) {
      const li = document.createElement('li');
      li.textContent = warning;
      warnEl.append(li);
    }
    show(warnEl, warnings.length > 0);
    show(banner, !bannerDismissed);
  }
}
