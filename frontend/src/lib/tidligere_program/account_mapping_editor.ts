/**
 * Inline row editor for `/tidligere-program/` pre-posting account mapping.
 *
 * Renders directly beneath the active table row (no modal), offers `<datalist>`
 * autocomplete from the company's lazy-loaded chart of accounts, validates live
 * against Myntos's NS 4102 guardrails, and supports keyboard Enter / Escape.
 */

import type { LedgerAccount, SaftSourceAccount } from '../api';
import { setStatus } from '../dom';
import {
  BANK_SPLIT_BASES,
  LOCKED_NON_BANK_ACCOUNTS,
  PAYMENT_ACCOUNTS,
  cleanSourceDescription,
  isBalanceSheetNumber,
  isBankSeriesTarget,
  validateMappingChoice,
  type EffectiveAccountState,
  type MappingDraft,
  type MappingDraftEntry,
} from './account_mapping_state';

export interface MappingEditorOptions {
  acc: SaftSourceAccount;
  eff: EffectiveAccountState;
  draft: MappingDraft;
  initialDraft: MappingDraft;
  balanceListId: string;
  pnlListId: string;
  getKontoplanMap: () => Map<string, LedgerAccount> | null;
  isKontoplanLoading: () => boolean;
  registerKontoplanReady: (cb: () => void) => void;
  onApply: (nextEntry: MappingDraftEntry | null) => void;
  onReset: () => void;
  onClose: () => void;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined) made.className = className;
  return made;
}

export function buildMappingEditorRow(options: MappingEditorOptions): HTMLTableRowElement {
  const {
    acc,
    eff,
    draft,
    balanceListId,
    pnlListId,
    getKontoplanMap,
    isKontoplanLoading,
    registerKontoplanReady,
    onApply,
    onReset,
    onClose,
  } = options;

  const editorTr = node('tr', undefined, 'map-editor-row');
  const td = node('td');
  td.colSpan = 4;
  const panel = node('div', undefined, 'map-editor');
  const fields = node('div', undefined, 'map-editor-fields');

  const numField = node('label', undefined, 'field map-editor-num');
  numField.append(node('span', 'Målkonto (4 sifre)'));
  const numInput = node('input');
  numInput.type = 'text';
  numInput.inputMode = 'numeric';
  numInput.maxLength = 4;
  numInput.autocomplete = 'off';
  const sideBalance = isBalanceSheetNumber(acc.default_target ?? acc.target_number);
  numInput.setAttribute('list', sideBalance ? balanceListId : pnlListId);
  numInput.value = eff.targetNumber;
  numField.append(numInput);

  const nameField = node('label', undefined, 'field map-editor-name');
  nameField.append(node('span', 'Kontonavn'));
  const nameInput = node('input');
  nameInput.type = 'text';
  nameInput.maxLength = 255;
  nameInput.value =
    draft[acc.source_id]?.description ??
    cleanSourceDescription(
      acc.source_id,
      acc.description,
      BANK_SPLIT_BASES.has(acc.default_target ?? '') ? 'Bankkonto' : 'Konto',
    );
  nameField.append(nameInput);

  fields.append(numField, nameField);
  panel.append(fields);

  const existingNote = node('p', undefined, 'card-hint map-existing-note');
  existingNote.hidden = true;
  panel.append(existingNote);

  const bankCheckWrap = node('label', undefined, 'map-bank-check');
  const bankCheck = node('input');
  bankCheck.type = 'checkbox';
  bankCheck.checked = eff.isBankAccount;
  bankCheckWrap.append(bankCheck, node('span', 'Merk som bankkonto'));
  bankCheckWrap.hidden = true;
  panel.append(bankCheckWrap);

  const loadingNote = node('p', 'Henter kontoplanen …', 'card-hint map-loading-note');
  loadingNote.hidden = !isKontoplanLoading();
  panel.append(loadingNote);

  const errNote = node('p', undefined, 'status map-editor-error');
  errNote.hidden = true;
  panel.append(errNote);

  let bankTouched = false;
  registerKontoplanReady(() => {
    loadingNote.hidden = true;
    updateEditorPreview(false);
  });
  bankCheck.addEventListener('change', () => {
    bankTouched = true;
    updateEditorPreview(false);
  });

  function lookupExisting(
    num: string,
  ): { number: string; description: string; is_bank_account: boolean } | null {
    const chart = getKontoplanMap();
    const fromChart = chart?.get(num);
    if (fromChart !== undefined) {
      return {
        number: fromChart.number,
        description: fromChart.description,
        is_bank_account: fromChart.is_bank_account,
      };
    }
    if (chart === null && num === acc.target_number && acc.target_exists) {
      return {
        number: acc.target_number,
        description: acc.target_description,
        is_bank_account: acc.is_bank_account,
      };
    }
    return null;
  }

  function updateEditorPreview(showIncompleteError: boolean): boolean {
    const target = numInput.value.trim();
    const fourDigits = /^[1-8]\d{3}$/.test(target);
    const existing = fourDigits ? lookupExisting(target) : null;

    if (existing !== null) {
      existingNote.replaceChildren(
        node('span', 'Eksisterende konto:'),
        document.createTextNode(' '),
        node('span', existing.number, 'map-code'),
        document.createTextNode(' '),
        node('span', existing.description),
      );
      existingNote.hidden = false;
      nameField.hidden = true;
    } else {
      existingNote.hidden = true;
      nameField.hidden = false;
    }

    const canToggleBank =
      fourDigits &&
      isBalanceSheetNumber(target) &&
      !PAYMENT_ACCOUNTS.has(target) &&
      !LOCKED_NON_BANK_ACCOUNTS.has(target) &&
      !(existing !== null && existing.is_bank_account);

    if (canToggleBank && !bankTouched) {
      bankCheck.checked =
        existing === null &&
        (isBankSeriesTarget(target) || BANK_SPLIT_BASES.has(acc.default_target ?? ''));
    }
    bankCheckWrap.hidden = !canToggleBank;

    const effectiveBank: boolean | null = !canToggleBank
      ? existing?.is_bank_account === true || PAYMENT_ACCOUNTS.has(target)
        ? true
        : null
      : bankCheck.checked
        ? true
        : false;

    if (target.length === 4 || showIncompleteError) {
      const result = validateMappingChoice({
        source: acc,
        targetNumber: target,
        isBankAccount: effectiveBank,
        existingByNumber: getKontoplanMap() ?? undefined,
      });
      if (!result.ok) {
        setStatus(errNote, result.error, 'error');
        return false;
      }
    }
    setStatus(errNote, '');
    return fourDigits;
  }

  function applyEdit(): void {
    const ok = updateEditorPreview(true);
    if (!ok) return;
    const target = numInput.value.trim();
    const existing = lookupExisting(target);
    const canToggleBank = !bankCheckWrap.hidden;
    const isBank: boolean | null = canToggleBank
      ? bankCheck.checked
        ? true
        : false
      : existing?.is_bank_account === true || PAYMENT_ACCOUNTS.has(target)
        ? true
        : null;
    const cleanedName = nameInput.value.trim().slice(0, 255) || null;
    const isPlainDefault =
      acc.default_target !== null &&
      target === acc.default_target &&
      existing !== null &&
      isBank !== true;
    onApply(
      isPlainDefault
        ? null
        : {
            target_number: target,
            description: existing !== null ? null : cleanedName,
            is_bank_account: isBank,
          },
    );
  }

  numInput.addEventListener('input', () => {
    bankTouched = false;
    updateEditorPreview(false);
  });
  panel.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
    } else if (event.key === 'Enter') {
      event.preventDefault();
      applyEdit();
    }
  });

  const actions = node('div', undefined, 'map-editor-actions');
  const applyBtn = node('button', 'Bruk', 'btn btn-primary btn-small');
  applyBtn.type = 'button';
  applyBtn.addEventListener('click', applyEdit);
  actions.append(applyBtn);

  const canReset =
    eff.isLocallyEdited ||
    (acc.default_target !== null && eff.targetNumber !== acc.default_target);
  if (canReset) {
    const resetBtn = node('button', 'Tilbakestill', 'btn btn-ghost btn-small');
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', onReset);
    actions.append(resetBtn);
  }

  const closeBtn = node('button', 'Avbryt', 'btn btn-ghost btn-small');
  closeBtn.type = 'button';
  closeBtn.addEventListener('click', onClose);
  actions.append(closeBtn);

  panel.append(actions);
  td.append(panel);
  editorTr.append(td);
  updateEditorPreview(false);
  window.requestAnimationFrame(() => numInput.focus());
  return editorTr;
}
