/**
 * Structured AI thinking controller and formatted AI output renderer for
 * `/innkommende/` (Mottatt).
 *
 * Replaces raw concatenated warning prose with:
 * - Animated Myntos loader mark + cycling truthful thinking status while KI runs.
 * - Scannable provenance chips (KI level, PSD2 bank match / FX conversion,
 *   § 5-1-1 compliance status).
 * - Concise, severity-styled finding rows with direct links (such as
 *   `/voec-og-importmva/` whenever VOEC or foreign import VAT applies).
 *
 * All dynamic DOM nodes use `textContent` (never `innerHTML`) and safe
 * relative links only.
 */

import {
  ApiError,
  analyzeIncomingMailStreaming,
  type CashFlowType,
  type IncomingMailDetail,
  type InvoiceSuggestion,
  type KiLevel,
  type NoteSeverity,
  type SuggestedCompositeLine,
  type SuggestionNote,
  type SuggestionOption,
  type SuggestionQuestion,
} from './api';
import { hasSuggestedCompositeLines } from './composite_lines';
import { clearStatus, el, setStatus, show } from './dom';
import { formatDecimalInput, formatExchangeRateValue, isoDate, kroner } from './format';
import { t, translateText } from './i18n';
import { mountInlineThinking, type LiveThinkingController } from './kithinking';
import { safeInternalPath } from './links';
import { kiLevelLabel } from './mottak_render';

const SVG_NS = 'http://www.w3.org/2000/svg';
const VOEC_HELP_PATH = '/voec-og-importmva/';

export interface MailKiThinkingController extends LiveThinkingController {
  abort?: () => void;
}

let latestKiRunSeq = 0;

function isAbortError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (
    typeof DOMException !== 'undefined' &&
    error instanceof DOMException &&
    error.name === 'AbortError'
  ) {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

/**
 * Return unanswered 1-tap clarification questions attached to a Mottatt AI
 * suggestion (Rule 12: never hide statutory ambiguities behind a 1-click post).
 */
export function actionableSuggestionQuestions(
  suggestion: Pick<InvoiceSuggestion, 'questions'> | null | undefined,
  answeredKeys?: ReadonlySet<string>,
): SuggestionQuestion[] {
  if (!suggestion || !Array.isArray(suggestion.questions)) return [];
  const open: SuggestionQuestion[] = [];
  for (const question of suggestion.questions) {
    if (!question || typeof question.text !== 'string' || question.text.trim() === '') continue;
    if (answeredKeys?.has(question.key)) continue;
    if (!Array.isArray(question.options)) continue;
    const usable = question.options.filter(
      (opt) => opt && typeof opt.label === 'string' && opt.label.trim() !== '' && opt.action !== 'add_pages',
    );
    if (usable.length === 0) continue;
    open.push({ ...question, options: usable });
  }
  return open;
}

/**
 * Apply one 1-tap clarification option deterministically onto the Mottatt
 * booking form without an extra LLM call.
 */
export function applyMailClarificationOption(
  option: SuggestionOption,
  callbacks: {
    mailModeSelect: HTMLSelectElement;
    mailTypeSelect: HTMLSelectElement;
    mailTaxSelect: HTMLSelectElement;
    syncBookingMode: () => void;
    syncTax: () => void;
    syncReverseCharge: () => void;
    onTaxPicked?: () => void;
    onTypeSuggested?: (typeCode: string) => void;
    onAccountSuggested?: (accountNumber: string) => void;
    onSingleSuggested?: () => void;
    onOpenSplit?: () => void;
    navigate?: (href: string) => void;
  },
): { navigated: boolean } {
  const navigate = callbacks.navigate ?? ((href: string) => window.location.assign(href));

  let handledInlineMode = false;
  if (option.action === 'unpaid_supplier_invoice') {
    callbacks.mailModeSelect.value = 'supplier_invoice';
    callbacks.syncBookingMode();
    handledInlineMode = true;
  } else if (option.action === 'paid_private_utlegg') {
    callbacks.mailModeSelect.value = 'private_outlay';
    callbacks.syncBookingMode();
    handledInlineMode = true;
  } else if (option.action === 'paid_now' || option.action === 'paid_bank') {
    callbacks.mailModeSelect.value = 'paid';
    callbacks.syncBookingMode();
    handledInlineMode = true;
  }

  if (!handledInlineMode && option.navigate_href) {
    const safeHref = safeInternalPath(option.navigate_href);
    if (safeHref !== null) {
      navigate(safeHref);
      return { navigated: true };
    }
  }

  if (option.collapse_composite) {
    callbacks.onSingleSuggested?.();
  }

  if (option.type_code !== null && option.type_code !== '') {
    if ([...callbacks.mailTypeSelect.options].some((o) => o.value === option.type_code)) {
      callbacks.mailTypeSelect.value = option.type_code;
    }
    callbacks.onTypeSuggested?.(option.type_code);
    callbacks.syncTax();
  }

  if (option.account_number) {
    callbacks.onAccountSuggested?.(option.account_number);
  }

  if (option.tax_code !== null && option.tax_code !== '') {
    const taxOpts = [...(callbacks.mailTaxSelect.options ?? [])];
    if (taxOpts.length === 0 || taxOpts.some((o) => o.value === option.tax_code)) {
      callbacks.mailTaxSelect.value = option.tax_code;
      callbacks.onTaxPicked?.();
      callbacks.syncReverseCharge();
    }
  }

  if (option.split && !option.collapse_composite) {
    callbacks.onOpenSplit?.();
  }

  return { navigated: false };
}

function createIconSvg(severity: NoteSeverity): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 18 18');
  svg.setAttribute('width', '16');
  svg.setAttribute('height', '16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', 'mail-ki-note-icon');

  if (severity === 'danger') {
    const circle = document.createElementNS(SVG_NS, 'circle');
    circle.setAttribute('cx', '9');
    circle.setAttribute('cy', '9');
    circle.setAttribute('r', '7.25');
    circle.setAttribute('stroke', 'currentColor');
    circle.setAttribute('stroke-width', '1.6');
    const line = document.createElementNS(SVG_NS, 'path');
    line.setAttribute('d', 'M9 5.2v4.3M9 12.2v.4');
    line.setAttribute('stroke', 'currentColor');
    line.setAttribute('stroke-width', '1.7');
    line.setAttribute('stroke-linecap', 'round');
    svg.append(circle, line);
    return svg;
  }

  if (severity === 'warn') {
    const tri = document.createElementNS(SVG_NS, 'path');
    tri.setAttribute(
      'd',
      'M8.1 3.1 2.1 13.7a1 1 0 0 0 .87 1.5h12.06a1 1 0 0 0 .87-1.5L9.9 3.1a1 1 0 0 0-1.8 0Z',
    );
    tri.setAttribute('stroke', 'currentColor');
    tri.setAttribute('stroke-width', '1.5');
    tri.setAttribute('stroke-linejoin', 'round');
    const mark = document.createElementNS(SVG_NS, 'path');
    mark.setAttribute('d', 'M9 7v3.2M9 12.4v.35');
    mark.setAttribute('stroke', 'currentColor');
    mark.setAttribute('stroke-width', '1.6');
    mark.setAttribute('stroke-linecap', 'round');
    svg.append(tri, mark);
    return svg;
  }

  if (severity === 'ok') {
    const circle = document.createElementNS(SVG_NS, 'circle');
    circle.setAttribute('cx', '9');
    circle.setAttribute('cy', '9');
    circle.setAttribute('r', '7.25');
    circle.setAttribute('stroke', 'currentColor');
    circle.setAttribute('stroke-width', '1.5');
    const check = document.createElementNS(SVG_NS, 'path');
    check.setAttribute('d', 'M5.8 9.2 8 11.4l4.4-4.6');
    check.setAttribute('stroke', 'currentColor');
    check.setAttribute('stroke-width', '1.6');
    check.setAttribute('stroke-linecap', 'round');
    check.setAttribute('stroke-linejoin', 'round');
    svg.append(circle, check);
    return svg;
  }

  const circle = document.createElementNS(SVG_NS, 'circle');
  circle.setAttribute('cx', '9');
  circle.setAttribute('cy', '9');
  circle.setAttribute('r', '7.25');
  circle.setAttribute('stroke', 'currentColor');
  circle.setAttribute('stroke-width', '1.5');
  const iPath = document.createElementNS(SVG_NS, 'path');
  iPath.setAttribute('d', 'M9 8.2v4.1M9 5.7v.35');
  iPath.setAttribute('stroke', 'currentColor');
  iPath.setAttribute('stroke-width', '1.6');
  iPath.setAttribute('stroke-linecap', 'round');
  svg.append(circle, iPath);
  return svg;
}

function createSparkIconSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const spark = document.createElementNS(SVG_NS, 'path');
  spark.setAttribute(
    'd',
    'M10 2.5 11.7 7.1 16.3 8.8 11.7 10.5 10 15.1 8.3 10.5 3.7 8.8 8.3 7.1 10 2.5Z',
  );
  spark.setAttribute('stroke', 'currentColor');
  spark.setAttribute('stroke-width', '1.5');
  spark.setAttribute('stroke-linejoin', 'round');
  svg.append(spark);
  return svg;
}

function formatForeignAmount(amount: string, currency: string): string {
  return `${formatDecimalInput(amount, { group: true, minFractionDigitsIfNonInteger: 2 })} ${currency}`;
}

/**
 * Normalize structured notes from `suggestion.notes`, or gracefully derive
 * structured findings from legacy cached `warnings` arrays so already-cached
 * inbox items immediately render cleanly without waiting for re-analysis.
 */
export function normalizeSuggestionNotes(suggestion: InvoiceSuggestion): SuggestionNote[] {
  if (Array.isArray(suggestion.notes) && suggestion.notes.length > 0) {
    return suggestion.notes;
  }

  const derived: SuggestionNote[] = [];
  if (suggestion.bilag_required && suggestion.bilag_warning) {
    derived.push({
      code: 'illegal_bilag',
      severity: 'danger',
      title: t('Ikke gyldig som bilag alene (§ 5-1-1)', 'Not a valid voucher on its own (§ 5-1-1)'),
      body: translateText(suggestion.bilag_warning),
    });
  }

  for (const rawWarning of suggestion.warnings) {
    const text = rawWarning.trim();
    if (!text) continue;
    if (suggestion.bilag_warning && text === suggestion.bilag_warning.trim()) continue;
    const low = text.toLowerCase();

    if (low.includes('voec')) {
      derived.push({
        code: 'voec_vat',
        severity: 'warn',
        title: t('VOEC-mva (25 %) gir ikke fradrag', 'VOEC VAT (25%) is not deductible'),
        body: t(
          'VOEC-mva gjelder bare forbrukere, så mva-koden er satt til 0 og hele beløpet føres som kostnad. Oppgi org.nr. hos selgeren ved neste kjøp.',
          'VOEC applies only to consumers, so VAT code is set to 0 and the full amount is expensed. Register your org. number with the seller on future orders.',
        ),
        link_href: VOEC_HELP_PATH,
        link_label: t('Hvorfor? Les om VOEC og import-mva', 'Why? Read about VOEC and import VAT'),
      });
      continue;
    }

    if (
      low.includes('innførselsmva') ||
      low.includes('tollpass') ||
      low.includes('omvendt avgiftsplikt') ||
      low.includes('import vat')
    ) {
      derived.push({
        code: 'foreign_import_vat',
        severity: 'info',
        title: t('Innførselsmva eller omvendt avgiftsplikt', 'Import VAT or reverse charge'),
        body: t(
          'Mva-koden er satt til 0 på selve bilaget. For varer føres innførselsmva fra tolldeklarasjonen; for tjenester gjelder omvendt avgiftsplikt (kode 86).',
          'VAT code is set to 0 on the invoice itself. For goods, report import VAT from the customs declaration; for services, use reverse charge (code 86).',
        ),
        link_href: VOEC_HELP_PATH,
        link_label: t('Les om VOEC og import-mva', 'Read about VOEC and import VAT'),
      });
      continue;
    }

    if (low.includes('norges bank') && low.includes('regnet om')) {
      const ccy = suggestion.currency_code ?? '';
      const printed =
        suggestion.foreign_amount && ccy
          ? formatForeignAmount(suggestion.foreign_amount, ccy)
          : ccy;
      const nokText = suggestion.gross_amount ? kroner(suggestion.gross_amount) : '';
      const rateText = suggestion.exchange_rate
        ? formatExchangeRateValue(suggestion.exchange_rate)
        : '';
      const ratePart =
        rateText && suggestion.rate_quoted_on
          ? t(
              ` (kurs ${rateText} den ${isoDate(suggestion.rate_quoted_on)})`,
              ` (rate ${rateText} on ${isoDate(suggestion.rate_quoted_on)})`,
            )
          : '';
      derived.push({
        code: 'foreign_currency_converted',
        severity: 'info',
        title: ccy
          ? t(`Omregnet fra ${ccy} (Norges Bank)`, `Converted from ${ccy} (Norges Bank)`)
          : t('Omregnet valuta', 'Converted currency'),
        body:
          printed && nokText
            ? t(
                `${printed} ≈ ${nokText}${ratePart}. Juster til faktisk belastet beløp fra banken.`,
                `${printed} ≈ ${nokText}${ratePart}. Adjust to the actual NOK amount charged by your bank.`,
              )
            : translateText(text),
      });
      continue;
    }

    derived.push({
      code: 'general_warning',
      severity: low.includes('duplikat') || low.includes('duplicate') ? 'warn' : 'info',
      title: t('Merknad fra KI', 'AI note'),
      body: translateText(text),
    });
  }

  return derived;
}

/**
 * Mount the shared inline live thinking widget inside `#mail-ki-thinking`.
 *
 * Receives real SSE `status` events (PDF text extraction, category/field
 * filling, Norges Bank FX, PSD2 bank lookup, § 5-1-1 compliance) and live
 * Smart/Ultra reasoning tokens, with each real step paced cleanly on a 2-second
 * beat with an expandable step timeline and zero fake rotating filler.
 */
export function startMailKiThinking(
  container: HTMLElement,
  options: { levelLabel: string; hasPsd2?: boolean },
): MailKiThinkingController {
  return mountInlineThinking(container, {
    initialLabel: t(
      `Leser vedlegget med KI (${options.levelLabel}) …`,
      `Reading attachment with AI (${options.levelLabel}) …`,
    ),
    hasAttachments: true,
    mode: 'pipeline',
  });
}

/** Render the structured AI output card (chips, scannable finding rows, and 1-tap clarification prompts). */
export function renderMailAiOutput(
  container: HTMLElement,
  suggestion: InvoiceSuggestion,
  options: {
    automatic: boolean;
    analyzedLevel?: KiLevel | string | null;
    answeredQuestionKeys?: ReadonlySet<string>;
    onAnswerOption?: (question: SuggestionQuestion, option: SuggestionOption) => void;
  },
): void {
  container.replaceChildren();

  const levelName = kiLevelLabel(suggestion.ki_level ?? options.analyzedLevel);
  const notes = normalizeSuggestionNotes(suggestion);
  const openQuestions = actionableSuggestionQuestions(suggestion, options.answeredQuestionKeys);
  const hasDanger = notes.some((n) => n.severity === 'danger') || Boolean(suggestion.bilag_required);

  // Top summary strip: compact provenance & amount/compliance badges.
  const metaRow = document.createElement('div');
  metaRow.className = 'mail-ki-meta-row';

  const levelChip = document.createElement('span');
  levelChip.className = 'mail-ki-chip mail-ki-chip-level';
  levelChip.append(
    createSparkIconSvg(),
    document.createTextNode(
      options.automatic
        ? t(`KI (${levelName}) · auto`, `AI (${levelName}) · auto`)
        : t(`KI · ${levelName}`, `AI · ${levelName}`),
    ),
  );
  metaRow.append(levelChip);

  if (suggestion.bank_match) {
    const bankChip = document.createElement('span');
    bankChip.className = 'mail-ki-chip mail-ki-chip-ok';
    bankChip.textContent = t(
      `Fra banken: ${kroner(suggestion.bank_match.amount)} (${isoDate(suggestion.bank_match.booking_date)})`,
      `From bank: ${kroner(suggestion.bank_match.amount)} (${isoDate(suggestion.bank_match.booking_date)})`,
    );
    metaRow.append(bankChip);
  } else if (suggestion.foreign_amount && suggestion.currency_code && suggestion.gross_amount) {
    const fxChip = document.createElement('span');
    fxChip.className = 'mail-ki-chip';
    fxChip.textContent = `${formatForeignAmount(suggestion.foreign_amount, suggestion.currency_code)} → ${kroner(suggestion.gross_amount)}`;
    metaRow.append(fxChip);
  }

  if (hasDanger) {
    const badChip = document.createElement('span');
    badChip.className = 'mail-ki-chip mail-ki-chip-danger';
    badChip.textContent = t('Mangler bilagskrav', 'Missing voucher requirements');
    metaRow.append(badChip);
  }

  container.append(metaRow);

  if (notes.length === 0 && openQuestions.length === 0) {
    const okRow = document.createElement('p');
    okRow.className = 'mail-ki-clean-note';
    okRow.append(
      createIconSvg('ok'),
      document.createTextNode(
        t(
          'Fylt ut fra vedlegget. Kontroller feltene før du bokfører.',
          'Filled from the attachment. Review the fields before posting.',
        ),
      ),
    );
    container.append(okRow);
    show(container, true);
    return;
  }

  if (notes.length > 0) {
    const list = document.createElement('ul');
    list.className = 'mail-ki-notes';
    for (const note of notes) {
      const li = document.createElement('li');
      li.className = 'mail-ki-note';
      li.dataset.severity = note.severity;

      const iconWrap = document.createElement('span');
      iconWrap.className = 'mail-ki-note-icon-wrap';
      iconWrap.append(createIconSvg(note.severity));

      const content = document.createElement('div');
      content.className = 'mail-ki-note-content';

      const titleEl = document.createElement('p');
      titleEl.className = 'mail-ki-note-title';
      titleEl.textContent = translateText(note.title);
      content.append(titleEl);

      if (note.body && note.body.trim() !== note.title.trim()) {
        const bodyEl = document.createElement('p');
        bodyEl.className = 'mail-ki-note-body';
        bodyEl.textContent = translateText(note.body);
        content.append(bodyEl);
      }

      const safeHref = safeInternalPath(note.link_href);
      if (safeHref !== null) {
        const link = document.createElement('a');
        link.className = 'mail-ki-note-link';
        link.href = safeHref;
        link.textContent = `${translateText(
          note.link_label ?? t('Les mer', 'Read more'),
        )} →`;
        content.append(link);
      }

      li.append(iconWrap, content);
      list.append(li);
    }
    container.append(list);
  }

  if (openQuestions.length > 0) {
    const qWrap = document.createElement('div');
    qWrap.className = 'mail-ki-questions';
    for (const question of openQuestions) {
      const qBox = document.createElement('div');
      qBox.className = 'mail-ki-question';
      qBox.dataset.questionKey = question.key;

      const qText = document.createElement('p');
      qText.className = 'mail-ki-question-text';
      qText.textContent = translateText(question.text);

      const qOpts = document.createElement('div');
      qOpts.className = 'mail-ki-question-options';
      for (const opt of question.options) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-soft btn-small mail-ki-option-btn';
        if (opt.action) btn.dataset.action = opt.action;
        btn.textContent = translateText(opt.label);
        btn.addEventListener('click', () => {
          options.onAnswerOption?.(question, opt);
        });
        qOpts.append(btn);
      }

      qBox.append(qText, qOpts);
      qWrap.append(qBox);
    }
    container.append(qWrap);
  }
  show(container, true);
}

function ensureEmptyTaxOption(select: HTMLSelectElement): void {
  let empty = [...select.options].find((opt) => opt.value === '');
  if (empty === undefined) {
    empty = document.createElement('option');
    empty.value = '';
    empty.disabled = true;
    empty.textContent = t('Velg mva-kode', 'Choose VAT code');
    select.prepend(empty);
  }
  select.value = '';
}

/** Apply an automatic or on-demand KI proposal onto the Mottatt booking form. */
export function applyMailAiSuggestion(
  suggestion: InvoiceSuggestion,
  options: {
    mailTypeSelect: HTMLSelectElement;
    mailTaxSelect: HTMLSelectElement;
    mailPartySelect: HTMLSelectElement;
    catalogueTypes?: readonly CashFlowType[];
    syncTax: () => void;
    syncReverseCharge: () => void;
    onTypeSuggested?: (typeCode: string) => void;
    onAccountSuggested?: (accountNumber: string) => void;
    onCompositeSuggested?: (lines: SuggestedCompositeLine[]) => void;
    onSingleSuggested?: () => void;
    answeredQuestionKeys?: ReadonlySet<string>;
    onAnswerOption?: (question: SuggestionQuestion, option: SuggestionOption) => void;
    automatic: boolean;
    analyzedLevel?: KiLevel | string | null;
  },
): void {
  if (hasSuggestedCompositeLines(suggestion) && options.onCompositeSuggested) {
    options.onCompositeSuggested(suggestion.suggested_lines!);
  } else {
    options.onSingleSuggested?.();
    if (suggestion.type_code) {
      const typeOpts = [...(options.mailTypeSelect.options ?? [])];
      if (typeOpts.length === 0 || typeOpts.some((o) => o.value === suggestion.type_code)) {
        options.mailTypeSelect.value = suggestion.type_code;
      }
      options.onTypeSuggested?.(suggestion.type_code);
      options.syncTax();
    }
    if (suggestion.account_number) {
      options.onAccountSuggested?.(suggestion.account_number);
    }
    if (suggestion.tax_code) {
      const taxOpts = [...(options.mailTaxSelect.options ?? [])];
      if (taxOpts.length === 0 || taxOpts.some((o) => o.value === suggestion.tax_code)) {
        options.mailTaxSelect.value = suggestion.tax_code;
      }
      options.syncReverseCharge();
    } else if (suggestion.type_code === 'mva_innforsel') {
      const chosen = options.catalogueTypes?.find((entry) => entry.code === suggestion.type_code);
      if (chosen !== undefined && chosen.default_tax_code !== '') {
        options.mailTaxSelect.value = chosen.default_tax_code;
        options.syncReverseCharge();
      }
    } else {
      // Unresolved or conflicting VAT (tax_code === null): leave unselected
      // rather than silently locking in a stale default like code 1 (25%).
      ensureEmptyTaxOption(options.mailTaxSelect);
      options.syncReverseCharge();
    }
    if (suggestion.gross_amount) {
      el<HTMLInputElement>('#mail-book-amount').value = formatDecimalInput(
        suggestion.gross_amount,
        { minFractionDigitsIfNonInteger: 2 },
      );
    }
  }
  if (suggestion.occurred_on) {
    el<HTMLInputElement>('#mail-book-date').value = suggestion.occurred_on;
  }
  if (suggestion.description) {
    el<HTMLInputElement>('#mail-book-desc').value = suggestion.description;
  }
  if (suggestion.party_id !== null) {
    const partyVal = String(suggestion.party_id);
    const partyOpts = [...(options.mailPartySelect.options ?? [])];
    if (partyOpts.length === 0 || partyOpts.some((o) => o.value === partyVal)) {
      options.mailPartySelect.value = partyVal;
    }
  }
  if (suggestion.invoice_number) {
    el<HTMLInputElement>('#mail-book-invoice-number').value = suggestion.invoice_number;
  }

  const output = el('#mail-ki-output');
  renderMailAiOutput(output, suggestion, {
    automatic: options.automatic,
    analyzedLevel: options.analyzedLevel,
    answeredQuestionKeys: options.answeredQuestionKeys,
    onAnswerOption: options.onAnswerOption,
  });
}

/** Stop any active Mottatt KI thinking animation, abort in-flight SSE, and clear its DOM slot cleanly. */
export function clearMailKiThinking(controller: MailKiThinkingController | null): null {
  latestKiRunSeq += 1;
  if (controller !== null) {
    controller.abort?.();
    controller.stop();
  }
  const slot = el('#mail-ki-thinking');
  slot.replaceChildren();
  show(slot, false);
  const kiBtn = document.querySelector<HTMLButtonElement>('#mail-ki-btn');
  if (kiBtn !== null) kiBtn.disabled = false;
  return null;
}

/** Run streaming KI analysis for the currently selected Mottatt document. */
export function runMailKiAnalysis(options: {
  companyId: number;
  doc: IncomingMailDetail;
  level: KiLevel;
  hasPsd2: boolean;
  mailKiBtn: HTMLButtonElement;
  mailDetailStatus: HTMLElement;
  mailTypeSelect: HTMLSelectElement;
  mailTaxSelect: HTMLSelectElement;
  mailPartySelect: HTMLSelectElement;
  catalogueTypes?: readonly CashFlowType[];
  syncTax: () => void;
  syncReverseCharge: () => void;
  onTypeSuggested?: (typeCode: string) => void;
  onAccountSuggested?: (accountNumber: string) => void;
  onCompositeSuggested?: (lines: SuggestedCompositeLine[]) => void;
  onSingleSuggested?: () => void;
  getAnsweredQuestionKeys?: () => ReadonlySet<string>;
  onAnswerOption?: (question: SuggestionQuestion, option: SuggestionOption) => void;
  isStillSelected: (docId: number) => boolean;
  onAnswered: (requested: KiLevel, actual: KiLevel | null | undefined) => void;
  onSuggestionApplied: (suggestion: InvoiceSuggestion, level: KiLevel) => void;
  onActiveThinkingChange: (ctrl: MailKiThinkingController | null) => void;
  previousThinking: MailKiThinkingController | null;
}): void {
  const { doc, level, mailKiBtn, mailDetailStatus } = options;
  if (options.previousThinking !== null) {
    options.previousThinking.abort?.();
    options.previousThinking.stop();
  }
  const runSeq = ++latestKiRunSeq;
  const abortController = new AbortController();
  mailKiBtn.disabled = true;
  clearStatus(mailDetailStatus);
  const thinkingSlot = el('#mail-ki-thinking');
  const outputSlot = el('#mail-ki-output');
  show(outputSlot, false);
  const baseThinking = startMailKiThinking(thinkingSlot, {
    levelLabel: kiLevelLabel(level),
    hasPsd2: options.hasPsd2,
  });
  const thinking: MailKiThinkingController = {
    ...baseThinking,
    abort: () => abortController.abort(),
  };
  options.onActiveThinkingChange(thinking);
  void analyzeIncomingMailStreaming(options.companyId, doc.id, level, {
    signal: abortController.signal,
    onStatus: (status) => {
      if (runSeq !== latestKiRunSeq || !options.isStillSelected(doc.id)) return;
      thinking.pushStatus(status);
    },
    onThinking: (piece) => {
      if (runSeq !== latestKiRunSeq || !options.isStillSelected(doc.id)) return;
      thinking.appendThinking(piece);
    },
  })
    .then((suggestion) => {
      options.onAnswered(level, suggestion.ki_level);
      if (runSeq !== latestKiRunSeq || !options.isStillSelected(doc.id)) return;
      const done = thinking.finish();
      if (!done.hasThinking && done.steps.length === 0) {
        thinkingSlot.replaceChildren();
        show(thinkingSlot, false);
      }
      options.onActiveThinkingChange(null);
      const actualLevel = (suggestion.ki_level ?? level) as KiLevel;
      mailKiBtn.textContent = t('Les på nytt med KI', 'Re-read with AI');
      // Populate form fields and `#mail-ki-output` BEFORE `onSuggestionApplied`
      // so posting preview and compact card snapshot read the freshly applied values.
      applyMailAiSuggestion(suggestion, {
        mailTypeSelect: options.mailTypeSelect,
        mailTaxSelect: options.mailTaxSelect,
        mailPartySelect: options.mailPartySelect,
        catalogueTypes: options.catalogueTypes,
        syncTax: options.syncTax,
        syncReverseCharge: options.syncReverseCharge,
        onTypeSuggested: options.onTypeSuggested,
        onAccountSuggested: options.onAccountSuggested,
        onCompositeSuggested: options.onCompositeSuggested,
        onSingleSuggested: options.onSingleSuggested,
        answeredQuestionKeys: options.getAnsweredQuestionKeys?.(),
        onAnswerOption: options.onAnswerOption,
        automatic: false,
        analyzedLevel: actualLevel,
      });
      options.onSuggestionApplied(suggestion, actualLevel);
    })
    .catch((error: unknown) => {
      if (runSeq !== latestKiRunSeq || isAbortError(error, abortController.signal)) return;
      if (!options.isStillSelected(doc.id)) return;
      thinking.stop();
      thinkingSlot.replaceChildren();
      show(thinkingSlot, false);
      options.onActiveThinkingChange(null);
      if (doc.ai_suggestion) {
        show(outputSlot, true);
      }
      setStatus(
        mailDetailStatus,
        error instanceof ApiError
          ? error.message
          : t('Fikk ikke lest vedlegget med KI.', 'Could not read the attachment with AI.'),
      );
    })
    .finally(() => {
      if (runSeq === latestKiRunSeq) {
        mailKiBtn.disabled = false;
      }
    });
}
