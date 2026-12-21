/**
 * Collapsible existing-KID detector panel mounted inside `ocr_kid_settings.ts`.
 *
 * Helps users migrating from another Norwegian invoicing program (Fiken,
 * Tripletex, Conta, PowerOffice, Visma, etc.) match Myntos's KID length and
 * check-digit modulus to the OCR agreement that is already active in their bank,
 * preventing customer bank rejections (`INVALID_OCR`).
 */

import type { OcrKidFormat, OcrKidModulus } from './api';
import { show } from './dom';
import { t } from './i18n';
import { analyzeExistingKids } from './kid';

export interface ExistingKidDetectorOptions {
  getCurrentFormat: () => OcrKidFormat;
  isEditable: () => boolean;
  onApply: (suggested: {
    format: OcrKidFormat;
    length: number | null;
    modulus: OcrKidModulus;
  }) => void;
}

export interface ExistingKidDetectorHandle {
  element: HTMLDetailsElement;
  syncEditable: () => void;
  reset: () => void;
}

export function createExistingKidDetector(
  options: ExistingKidDetectorOptions,
): ExistingKidDetectorHandle {
  const details = document.createElement('details');
  details.className = 'kid-settings-match';

  const summary = document.createElement('summary');
  summary.className = 'kid-settings-match-summary';
  summary.textContent = t(
    'Bytter du fra et annet fakturaprogram? Sjekk gammel KID',
    'Switching from another invoicing program? Check an old KID',
  );

  const body = document.createElement('div');
  body.className = 'kid-settings-match-body';

  const intro = document.createElement('p');
  intro.className = 'kid-settings-hint';
  intro.textContent = t(
    'Har kontoen allerede en OCR-avtale i banken fra et tidligere program, må KID-lengde og modulus i Myntos stemme med den avtalen. Lim inn en eller to gamle KID-numre fra tidligere fakturaer for å finne lengde og modulus automatisk.',
    'If this account already has a bank OCR agreement from a previous program, KID length and modulus in Myntos must match that agreement. Paste one or two old KID numbers from previous invoices to detect the length and modulus automatically.',
  );

  const inputRow = document.createElement('div');
  inputRow.className = 'kid-settings-match-row';

  const inputLabel = document.createElement('label');
  inputLabel.className = 'kid-settings-field kid-settings-match-field';
  const labelText = document.createElement('span');
  labelText.textContent = t('Tidligere KID-nummer (ett eller to, skilt med mellomrom)', 'Previous KID number (one or two, separated by a space)');
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'kid-settings-match-input';
  input.autocomplete = 'off';
  input.spellcheck = false;
  input.inputMode = 'text';
  input.placeholder = t('F.eks. 000010427 000010435', 'E.g. 000010427 000010435');
  inputLabel.append(labelText, input);

  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'btn btn-ghost btn-small kid-settings-match-apply';
  applyBtn.textContent = t('Bruk dette oppsettet', 'Apply this setup');
  applyBtn.hidden = true;

  inputRow.append(inputLabel, applyBtn);

  const resultEl = document.createElement('p');
  resultEl.className = 'kid-settings-match-result';
  resultEl.setAttribute('role', 'status');
  resultEl.setAttribute('aria-live', 'polite');
  resultEl.hidden = true;

  body.append(intro, inputRow, resultEl);
  details.append(summary, body);

  let latestSuggested: {
    format: OcrKidFormat;
    length: number | null;
    modulus: OcrKidModulus;
  } | null = null;

  const evaluate = (): void => {
    const analysis = analyzeExistingKids(input.value, options.getCurrentFormat());
    latestSuggested = analysis.suggested;
    if (analysis.status === 'empty') {
      resultEl.textContent = '';
      delete resultEl.dataset.tone;
      show(resultEl, false);
      show(applyBtn, false);
      return;
    }
    resultEl.textContent = analysis.summary;
    resultEl.dataset.tone =
      analysis.status === 'matched'
        ? 'ok'
        : analysis.status === 'ambiguous'
          ? 'warn'
          : 'error';
    show(resultEl, true);
    show(applyBtn, analysis.suggested !== null && options.isEditable());
  };

  input.addEventListener('input', evaluate);

  applyBtn.addEventListener('click', () => {
    if (latestSuggested === null || !options.isEditable()) return;
    options.onApply(latestSuggested);
    resultEl.textContent = t(
      'Oppsettet er fylt inn over. Kontroller forhåndsvisningen og trykk «Lagre KID-innstillinger».',
      'The detected settings have been filled in above. Review the preview and press "Save KID settings".',
    );
    resultEl.dataset.tone = 'ok';
    show(resultEl, true);
  });

  return {
    element: details,
    syncEditable() {
      show(applyBtn, latestSuggested !== null && options.isEditable());
    },
    reset() {
      input.value = '';
      latestSuggested = null;
      resultEl.textContent = '';
      delete resultEl.dataset.tone;
      show(resultEl, false);
      show(applyBtn, false);
    },
  };
}
