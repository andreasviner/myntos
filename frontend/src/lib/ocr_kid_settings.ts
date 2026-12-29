/**
 * Reusable KID / OCR settings editor for Myntos.
 *
 * Powers both:
 *  - the native `<dialog>` opened directly from `/faktura/` (under Avansert and
 *    Innstillinger) and `/betalinger/` (under OCR og camt.054), and
 *  - the live signed-in inline editor card on `/kid-og-ocr/` so users can view
 *    and save their KID style, fixed/variable length, modulus, and OCR toggle
 *    side-by-side while filling out their bank's OCR order form.
 *
 * Every mutation goes through `updateBankAccount()` and refreshes the active
 * company record via `setActiveCompany()` so no page holds stale bank settings.
 */

import {
  ApiError,
  updateBankAccount,
  type BankAccount,
  type Company,
} from './api';
import { bankAccountKindOf } from './bank_account_kinds';
import { clearStatus, setStatus, show } from './dom';
import { kontonummer, osloToday } from './format';
import { t } from './i18n';
import {
  KID_DEFAULT_OPAQUE_LENGTH,
  KID_MAX_LENGTH,
  minKidLengthForFormat,
  normalizeKidFormat,
  normalizeKidModulus,
  ocrBankFormSpec,
} from './kid';
import { createExistingKidDetector } from './ocr_kid_detector';
import {
  accountOptionLabel,
  buildKidPreviewRows,
  readKidSettingsSelection,
  resolveInitialBankAccount,
  summarizeAccountKidSettings,
  type KidPreviewRow,
} from './ocr_kid_settings_helpers';
import { canInCompany, setActiveCompany } from './session';
import { activeCompanyId } from './tenant';

export {
  buildKidPreviewRows,
  readKidSettingsSelection,
  resolveInitialBankAccount,
  summarizeAccountKidSettings,
  type KidPreviewRow,
};

const DIALOG_ID = 'myntos-kid-settings-dialog';
let dialogOpenSeq = 0;

export interface KidSettingsEditorOptions {
  company: Company;
  /** Optional bank account to pre-select (defaults to the primary account). */
  initialBankAccountId?: number | null;
  /** Optional upcoming invoice number (e.g. "5" or "2026-0001") shown first in the live preview. */
  nextDocumentNumber?: string | null;
  /** Optional configured invoice-series prefix (e.g. "B2B1") so digit-bearing prefixes strip cleanly in live previews. */
  prefix?: string;
  /** Optional ISO date (YYYY-MM-DD) used for date/year-based KID previews. */
  issueDate?: string;
  mode: 'dialog' | 'inline';
  /** Show link to `/kid-og-ocr/` (hide when already on `/kid-og-ocr/`). */
  showGuideLink?: boolean;
  /** Show link to `/organisasjon/#selskap` (hide when already on `/organisasjon/`). */
  showManageAccountsLink?: boolean;
  /** Close callback used by dialog mode's Cancel / Close button and post-save close. */
  onClose?: () => void;
  /** Called right after `updateBankAccount()` succeeds with the updated company. */
  onSaved?: (savedCompany: Company, updatedAccountId: number) => void | Promise<void>;
  /** Automatically call `onClose()` after a successful save (default: true in dialog mode). */
  closeOnSave?: boolean;
}

export interface KidSettingsController {
  /** Replace the company data shown in the editor (e.g. after external updates). */
  updateCompany: (company: Company, preferredBankAccountId?: number | null) => void;
  /** Update the optional upcoming invoice number (and optional prefix) displayed in the preview table. */
  setNextDocumentNumber: (nextDocumentNumber: string | null, prefix?: string) => void;
}

/**
 * Mount the interactive KID/OCR settings editor inside `container`.
 *
 * Uses pure DOM builders (`textContent`, never `innerHTML`) and `.hidden` via
 * `show()` so it works safely inside both dialogs and public-page templates.
 */
export function mountKidSettingsEditor(
  container: HTMLElement,
  options: KidSettingsEditorOptions,
): KidSettingsController {
  let activeCompany = options.company;
  let nextDocNumber = options.nextDocumentNumber ?? null;
  let docPrefix = options.prefix ?? '';
  let selectedAccountId: number | null =
    resolveInitialBankAccount(activeCompany, options.initialBankAccountId)?.id ?? null;
  let saveSeq = 0;
  let saving = false;
  const containerWasConnected = Boolean(container.isConnected);

  const issueDate = options.issueDate || osloToday();
  const showGuideLink = options.showGuideLink ?? true;
  const showManageAccountsLink = options.showManageAccountsLink ?? true;
  const closeOnSave = options.closeOnSave ?? options.mode === 'dialog';

  const mayManage = (): boolean => canInCompany(activeCompany, 'organization:manage');
  const currentAccount = (): BankAccount | null =>
    resolveInitialBankAccount(activeCompany, selectedAccountId);

  const root = document.createElement('div');
  root.className = 'kid-settings-root';

  const emptyBox = document.createElement('div');
  emptyBox.className = 'kid-settings-empty';
  const emptyText = document.createElement('p');
  emptyText.textContent = t(
    'Selskapet har ingen registrert bankkonto ennå. Legg til mottakerkontoen under Innstillinger for selskapet for å konfigurere KID og OCR.',
    'This company has no registered bank account yet. Add your receiving bank account under Company settings to configure KID and OCR.',
  );
  const emptyLink = document.createElement('a');
  emptyLink.className = 'btn btn-primary btn-small';
  emptyLink.href = '/organisasjon/#selskap';
  emptyLink.textContent = t('Legg til bankkonto', 'Add bank account');
  emptyBox.append(emptyText, emptyLink);

  const form = document.createElement('form');
  form.className = 'kid-settings-form';
  form.noValidate = true;

  // --- Compact account + OCR toggle header ---
  const topBox = document.createElement('div');
  topBox.className = 'kid-settings-top';

  const accountBar = document.createElement('div');
  accountBar.className = 'kid-settings-account-bar';

  const singleAccountBox = document.createElement('div');
  singleAccountBox.className = 'kid-settings-account-single';
  const singleAccountLabel = document.createElement('span');
  singleAccountLabel.className = 'kid-settings-account-label';
  singleAccountLabel.textContent = t('Mottakerkonto', 'Receiving account');
  const singleAccountVal = document.createElement('strong');
  singleAccountVal.className = 'kid-settings-account-num';
  singleAccountBox.append(singleAccountLabel, singleAccountVal);

  const accountSelectWrap = document.createElement('label');
  accountSelectWrap.className = 'kid-settings-field kid-settings-account-picker';
  const accountSelectSpan = document.createElement('span');
  accountSelectSpan.textContent = t('Bankkonto', 'Bank account');
  const accountSelect = document.createElement('select');
  accountSelect.setAttribute('aria-label', t('Bankkonto', 'Bank account'));
  accountSelectWrap.append(accountSelectSpan, accountSelect);

  const ocrBadge = document.createElement('span');
  ocrBadge.className = 'kid-settings-pill';

  accountBar.append(singleAccountBox, accountSelectWrap, ocrBadge);

  const ocrToggleBox = document.createElement('div');
  ocrToggleBox.className = 'kid-settings-ocr-box';

  const ocrCheckLabel = document.createElement('label');
  ocrCheckLabel.className = 'kid-settings-check';
  const ocrCheck = document.createElement('input');
  ocrCheck.type = 'checkbox';
  const ocrCheckText = document.createElement('span');
  ocrCheckText.textContent = t(
    'Kontoen har OCR-avtale (KID) i banken',
    'Account has an OCR (KID) agreement with the bank',
  );
  ocrCheckLabel.append(ocrCheck, ocrCheckText);

  const ocrCheckHint = document.createElement('p');
  ocrCheckHint.className = 'kid-settings-hint';

  ocrToggleBox.append(ocrCheckLabel, ocrCheckHint);
  topBox.append(accountBar, ocrToggleBox);

  // --- Format / Length / Modulus grid ---
  const controlsGrid = document.createElement('div');
  controlsGrid.className = 'kid-settings-grid';

  const formatSelect = document.createElement('select');
  formatSelect.setAttribute('aria-label', t('KID-stil', 'KID style'));
  formatSelect.append(
    new Option(t('Unik KID (uten mønster)', 'Unique KID (no pattern)'), 'unik'),
    new Option(t('Dato + fakturanummer (ÅÅÅÅMMDD + nr.)', 'Date + invoice number (YYYYMMDD + no.)'), 'dato_faktura'),
    new Option(t('År + fakturanummer (ÅÅÅÅ + nr.)', 'Year + invoice number (YYYY + no.)'), 'aar_faktura'),
    new Option(t('Kun fakturanummer', 'Invoice number only'), 'faktura'),
  );

  const lengthSelect = document.createElement('select');
  lengthSelect.setAttribute('aria-label', t('KID-lengde', 'KID length'));

  const modulusSelect = document.createElement('select');
  modulusSelect.setAttribute('aria-label', t('Modulus (kontrollsiffer)', 'Modulus (check digit)'));
  modulusSelect.append(
    new Option(t('Modulus 10 (standard)', 'Modulus 10 (standard)'), 'mod10'),
    new Option(t('Modulus 11', 'Modulus 11'), 'mod11'),
  );

  const makeField = (labelText: string, control: HTMLSelectElement): HTMLLabelElement => {
    const lbl = document.createElement('label');
    lbl.className = 'kid-settings-field';
    const sp = document.createElement('span');
    sp.textContent = labelText;
    lbl.append(sp, control);
    return lbl;
  };

  controlsGrid.append(
    makeField(t('KID-stil', 'KID style'), formatSelect),
    makeField(t('KID-lengde', 'KID length'), lengthSelect),
    makeField(t('Modulus (kontrollsiffer)', 'Modulus (check digit)'), modulusSelect),
  );

  // --- Preview & Bank setup panels ---
  const panelsGrid = document.createElement('div');
  panelsGrid.className = 'kid-settings-panels';

  const previewPanel = document.createElement('div');
  previewPanel.className = 'kid-settings-panel';
  const previewTitle = document.createElement('p');
  previewTitle.className = 'kid-settings-panel-title';
  previewTitle.textContent = t('Eksempel på KID med dette oppsettet', 'Sample KIDs with this setup');
  const previewList = document.createElement('dl');
  previewList.className = 'kid-settings-preview-list';
  const previewNote = document.createElement('p');
  previewNote.className = 'kid-settings-preview-note';
  previewNote.textContent = t(
    'Eksempler: hver faktura får en ny, unik KID uten synlig mønster ved utstedelse.',
    'Samples: each invoice receives a new, unique KID with no visible pattern when issued.',
  );
  previewNote.hidden = true;
  previewPanel.append(previewTitle, previewList, previewNote);

  const bankPanel = document.createElement('div');
  bankPanel.className = 'kid-settings-panel';
  const bankTitle = document.createElement('p');
  bankTitle.className = 'kid-settings-panel-title';
  bankTitle.textContent = t('Dette legger du inn i bankens OCR-skjema', 'What to enter in your bank OCR form');
  const bankList = document.createElement('dl');
  bankList.className = 'kid-settings-bank-list';

  const makeBankRow = (term: string): HTMLElement => {
    const row = document.createElement('div');
    row.className = 'kid-settings-bank-row';
    const dt = document.createElement('dt');
    dt.textContent = term;
    const dd = document.createElement('dd');
    row.append(dt, dd);
    bankList.append(row);
    return dd;
  };
  const bankModulusVal = makeBankRow(t('Modulus', 'Modulus'));
  const bankLengthVal = makeBankRow(t('KID-lengde', 'KID length'));
  const bankRequireVal = makeBankRow(t('Må alle betalinger ha KID?', 'Require KID on all payments?'));
  bankPanel.append(bankTitle, bankList);

  panelsGrid.append(previewPanel, bankPanel);

  // --- Caution callout ---
  const warnBox = document.createElement('p');
  warnBox.className = 'kid-settings-warn';
  warnBox.hidden = true;

  // --- Read-only notice ---
  const readOnlyNote = document.createElement('p');
  readOnlyNote.className = 'kid-settings-hint';
  readOnlyNote.textContent = t(
    'Bare eier eller administrator kan endre KID- og OCR-innstillingene for selskapet.',
    'Only an owner or administrator can edit KID and OCR settings for this company.',
  );
  readOnlyNote.hidden = true;

  // --- Status & footer ---
  const statusEl = document.createElement('p');
  statusEl.className = 'status';
  statusEl.setAttribute('role', 'status');
  statusEl.hidden = true;

  const footer = document.createElement('div');
  footer.className = 'kid-settings-footer';

  const actions = document.createElement('div');
  actions.className = 'kid-settings-actions';

  const saveBtn = document.createElement('button');
  saveBtn.type = 'submit';
  saveBtn.className = 'btn btn-primary';
  saveBtn.textContent = t('Lagre KID-innstillinger', 'Save KID settings');

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn btn-ghost';
  closeBtn.textContent = t('Avbryt', 'Cancel');
  closeBtn.addEventListener('click', () => options.onClose?.());

  actions.append(saveBtn, closeBtn);

  const footerLinks = document.createElement('div');
  footerLinks.className = 'kid-settings-links';

  if (showGuideLink) {
    const guideLink = document.createElement('a');
    guideLink.href = '/kid-og-ocr/';
    guideLink.target = '_blank';
    guideLink.rel = 'noopener noreferrer';
    guideLink.textContent = t('Slik setter du opp OCR/KID i banken', 'How to set up OCR/KID with your bank');
    footerLinks.append(guideLink);
  }
  if (showManageAccountsLink) {
    const accountsLink = document.createElement('a');
    accountsLink.href = '/organisasjon/#selskap';
    accountsLink.textContent = t('Administrer bankkontoer', 'Manage bank accounts');
    footerLinks.append(accountsLink);
  }

  footer.append(actions, footerLinks);

  const existingKidDetector = createExistingKidDetector({
    getCurrentFormat: () => normalizeKidFormat(formatSelect.value),
    isEditable: () => mayManage() && !saving,
    onApply: (suggested) => {
      if (saving) return;
      formatSelect.value = suggested.format;
      modulusSelect.value = suggested.modulus;
      rebuildLengthOptions(suggested.length);
      clearStatus(statusEl);
      syncDerivedUi();
    },
  });

  form.append(
    topBox,
    controlsGrid,
    panelsGrid,
    existingKidDetector.element,
    warnBox,
    readOnlyNote,
    statusEl,
    footer,
  );

  root.append(emptyBox, form);
  container.replaceChildren(root);

  const isMounted = (): boolean =>
    containerWasConnected ? root.isConnected : container.contains(root);
  const syncControlsDisabled = (): void => {
    const locked = !mayManage() || saving;
    accountSelect.disabled = saving;
    ocrCheck.disabled = locked;
    formatSelect.disabled = locked;
    lengthSelect.disabled = locked;
    modulusSelect.disabled = locked;
    existingKidDetector.syncEditable();
  };

  const currentSelection = () => readKidSettingsSelection(formatSelect, lengthSelect, modulusSelect);

  const rebuildLengthOptions = (desiredLength: number | null): void => {
    const format = normalizeKidFormat(formatSelect.value);
    const minLen = minKidLengthForFormat(format);
    lengthSelect.replaceChildren();
    lengthSelect.append(
      new Option(
        format === 'unik'
          ? t(
              `Automatisk (fast ${KID_DEFAULT_OPAQUE_LENGTH} siffer)`,
              `Automatic (fixed ${KID_DEFAULT_OPAQUE_LENGTH} digits)`,
            )
          : t('Automatisk (variabel lengde)', 'Automatic (variable length)'),
        '',
      ),
    );
    for (let len = minLen; len <= KID_MAX_LENGTH; len += 1) {
      lengthSelect.append(
        new Option(t(`Fast ${len} siffer`, `Fixed ${len} digits`), String(len)),
      );
    }
    if (desiredLength !== null && desiredLength >= minLen && desiredLength <= KID_MAX_LENGTH) {
      lengthSelect.value = String(desiredLength);
    } else if (desiredLength !== null && desiredLength < minLen) {
      lengthSelect.value = String(
        format === 'dato_faktura'
          ? Math.max(minLen, 12)
          : format === 'unik'
            ? KID_DEFAULT_OPAQUE_LENGTH
            : minLen,
      );
    } else {
      lengthSelect.value = '';
    }
  };

  const syncDerivedUi = (): void => {
    const cfg = currentSelection();
    const enabled = ocrCheck.checked;

    ocrBadge.textContent = enabled
      ? t('OCR aktiv', 'OCR active')
      : t('OCR ikke aktivert ennå', 'OCR not enabled yet');
    ocrBadge.dataset.state = enabled ? 'active' : 'inactive';

    ocrCheckHint.textContent = enabled
      ? t(
          'Nye norske NOK-fakturaer til denne kontoen får KID automatisk. Kontroller at banken har aktivert OCR-avtalen, og at KID-lengde og modulus under stemmer med avtalen i banken.',
          'New domestic NOK invoices to this account receive a KID automatically. Verify that your bank has activated the OCR agreement and that the KID length and modulus below match your bank contract.',
        )
      : t(
          'KID er slått av inntil du krysser av her. Du kan likevel velge og lagre oppsettet mens du bestiller OCR i banken eller tilpasser en eksisterende avtale.',
          'KID stays off until you check this box. You can still configure and save your setup while ordering OCR from your bank or matching an existing agreement.',
        );

    const previewRows = buildKidPreviewRows({
      nextDocumentNumber: nextDocNumber,
      prefix: docPrefix,
      issueDate,
      format: cfg.format,
      length: cfg.length,
      modulus: cfg.modulus,
    });
    previewList.replaceChildren();
    for (const row of previewRows) {
      const item = document.createElement('div');
      item.className = 'kid-settings-preview-row';
      const dt = document.createElement('dt');
      dt.textContent = row.label;
      const dd = document.createElement('dd');
      const code = document.createElement('code');
      code.className = 'kid-settings-code';
      code.textContent = row.kid;
      const count = document.createElement('span');
      count.className = 'kid-settings-digits';
      count.textContent = t(`${row.length} siffer`, `${row.length} digits`);
      dd.append(code, count);
      item.append(dt, dd);
      previewList.append(item);
    }
    show(previewNote, cfg.format === 'unik');

    const spec = ocrBankFormSpec(cfg);
    bankModulusVal.textContent = spec.modulusLabel;
    bankLengthVal.textContent = spec.kidLengthsLabel;
    bankRequireVal.textContent = spec.requireKidLabel;

    if (spec.warning !== null) {
      warnBox.textContent = spec.warning;
      show(warnBox, true);
    } else {
      warnBox.textContent = '';
      show(warnBox, false);
    }
  };

  const loadAccountIntoForm = (account: BankAccount): void => {
    selectedAccountId = account.id;
    ocrCheck.checked = Boolean(account.ocr_enabled);
    formatSelect.value = normalizeKidFormat(account.ocr_kid_format);
    modulusSelect.value = normalizeKidModulus(account.ocr_kid_modulus);
    rebuildLengthOptions(account.ocr_kid_length ?? null);
    existingKidDetector.reset();
    existingKidDetector.syncEditable();
    clearStatus(statusEl);
    syncDerivedUi();
  };

  const syncCompanyUi = (): void => {
    const accounts = activeCompany.bank_accounts.filter(
      (konto) => bankAccountKindOf(konto) === 'norsk_bank',
    );
    const hasAccounts = accounts.length > 0;
    show(emptyBox, !hasAccounts);
    show(form, hasAccounts);
    if (!hasAccounts) return;

    const editable = mayManage();
    const multiple = accounts.length > 1;
    const account = currentAccount() ?? accounts[0]!;
    selectedAccountId = account.id;

    show(singleAccountBox, !multiple);
    show(accountSelectWrap, multiple);

    if (multiple) {
      accountSelect.replaceChildren();
      for (const konto of accounts) {
        accountSelect.append(new Option(accountOptionLabel(konto), String(konto.id)));
      }
      accountSelect.value = String(account.id);
    } else {
      singleAccountVal.textContent = accountOptionLabel(account);
    }

    syncControlsDisabled();
    show(saveBtn, editable);
    show(readOnlyNote, !editable);
    show(closeBtn, options.mode === 'dialog');
    closeBtn.textContent = editable ? t('Avbryt', 'Cancel') : t('Lukk', 'Close');

    loadAccountIntoForm(account);
  };

  accountSelect.addEventListener('change', () => {
    if (saving) return;
    const id = Number.parseInt(accountSelect.value, 10);
    const chosen = activeCompany.bank_accounts.find((konto) => konto.id === id);
    if (chosen) loadAccountIntoForm(chosen);
  });

  ocrCheck.addEventListener('change', () => { clearStatus(statusEl); syncDerivedUi(); });
  formatSelect.addEventListener('change', () => {
    clearStatus(statusEl);
    rebuildLengthOptions(currentSelection().length);
    syncDerivedUi();
  });
  lengthSelect.addEventListener('change', () => { clearStatus(statusEl); syncDerivedUi(); });
  modulusSelect.addEventListener('change', () => { clearStatus(statusEl); syncDerivedUi(); });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const account = currentAccount();
    if (account === null || !mayManage() || saving || saveBtn.disabled) return;
    clearStatus(statusEl);

    const cfg = currentSelection();
    const requestCompanyId = activeCompany.id;
    const mySeq = ++saveSeq;
    const defaultLabel = t('Lagre KID-innstillinger', 'Save KID settings');
    saving = true;
    saveBtn.disabled = true;
    saveBtn.textContent = t('Lagrer …', 'Saving …');
    syncControlsDisabled();

    const isStale = (): boolean => {
      const currentTenant = activeCompanyId();
      return (
        mySeq !== saveSeq ||
        !isMounted() ||
        activeCompany.id !== requestCompanyId ||
        (currentTenant !== null && currentTenant !== requestCompanyId)
      );
    };

    try {
      let saved: Company;
      try {
        saved = await updateBankAccount(requestCompanyId, account.id, {
          ocr_enabled: ocrCheck.checked,
          ocr_kid_format: cfg.format,
          ocr_kid_length: cfg.length,
          ocr_kid_modulus: cfg.modulus,
        });
      } catch (error) {
        if (!isStale()) {
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t('Fikk ikke lagret KID-innstillingene.', 'Could not save KID settings.'),
            'error',
          );
        }
        return;
      }

      if (isStale()) return;
      activeCompany = saved;
      setActiveCompany(saved);
      const updatedAcct = resolveInitialBankAccount(saved, account.id);
      if (updatedAcct) {
        loadAccountIntoForm(updatedAcct);
        if (accountSelect.options.length > 0) accountSelect.value = String(updatedAcct.id);
      }
      try {
        await options.onSaved?.(saved, account.id);
      } catch {
        // Post-save page refresh failures must not report the already-saved change as failed.
      }
      if (isStale()) return;

      if (closeOnSave && options.onClose) {
        options.onClose();
      } else {
        setStatus(
          statusEl,
          t(
            `KID-innstillingene for ${kontonummer(account.account)} er lagret.`,
            `KID settings for ${kontonummer(account.account)} have been saved.`,
          ),
          'ok',
        );
      }
    } finally {
      if (mySeq === saveSeq) {
        saving = false;
        saveBtn.disabled = false;
        saveBtn.textContent = defaultLabel;
        syncControlsDisabled();
      }
    }
  });

  syncCompanyUi();

  return {
    updateCompany(nextCompany: Company, preferredBankAccountId?: number | null) {
      if (nextCompany.id !== activeCompany.id) {
        saveSeq += 1;
        saving = false;
        saveBtn.disabled = false;
        saveBtn.textContent = t('Lagre KID-innstillinger', 'Save KID settings');
      }
      activeCompany = nextCompany;
      if (preferredBankAccountId !== undefined) {
        selectedAccountId = preferredBankAccountId;
      }
      syncCompanyUi();
    },
    setNextDocumentNumber(next: string | null, prefix?: string) {
      nextDocNumber = next;
      if (prefix !== undefined) {
        docPrefix = prefix;
      }
      if (
        activeCompany.bank_accounts.some((konto) => bankAccountKindOf(konto) === 'norsk_bank')
      ) {
        syncDerivedUi();
      }
    },
  };
}

export interface OpenKidSettingsDialogOptions {
  company: Company;
  bankAccountId?: number | null;
  nextDocumentNumber?: string | null;
  prefix?: string;
  issueDate?: string;
  showGuideLink?: boolean;
  showManageAccountsLink?: boolean;
  onSaved?: (savedCompany: Company, updatedAccountId: number) => void | Promise<void>;
}

/**
 * Open the shared native `<dialog>` for editing a bank account's KID/OCR
 * settings directly from `/faktura/`, `/betalinger/`, or any other page.
 */
export function openKidSettingsDialog(options: OpenKidSettingsDialogOptions): void {
  let existing = document.getElementById(DIALOG_ID) as HTMLDialogElement | null;
  if (existing === null) {
    existing = document.createElement('dialog');
    existing.id = DIALOG_ID;
    existing.className = 'kid-settings-dialog';
    existing.setAttribute('aria-labelledby', `${DIALOG_ID}-title`);
    const created = existing;
    created.addEventListener('click', (event) => {
      if (event.target === created) created.close();
    });
    document.body.append(created);
  }
  const dialog = existing;

  const head = document.createElement('div');
  head.className = 'kid-settings-dialog-head';

  const titleWrap = document.createElement('div');
  const title = document.createElement('h2');
  title.id = `${DIALOG_ID}-title`;
  title.className = 'kid-settings-dialog-title';
  title.textContent = t('KID- og OCR-innstillinger', 'KID and OCR settings');
  const subtitle = document.createElement('p');
  subtitle.className = 'kid-settings-dialog-sub';
  subtitle.textContent = t(
    'Velg KID-stil, fast eller variabel lengde og kontrollsiffer slik at det stemmer med OCR-avtalen i banken.',
    'Choose KID style, fixed or variable length, and check digit to match your bank OCR agreement.',
  );
  titleWrap.append(title, subtitle);

  const myDialogSeq = ++dialogOpenSeq;
  const closeCurrentDialog = () => {
    if (dialogOpenSeq === myDialogSeq && dialog.open) dialog.close();
  };

  const xBtn = document.createElement('button');
  xBtn.type = 'button';
  xBtn.className = 'btn btn-ghost btn-small';
  xBtn.textContent = t('Lukk', 'Close');
  xBtn.addEventListener('click', closeCurrentDialog);

  head.append(titleWrap, xBtn);

  const body = document.createElement('div');
  body.className = 'kid-settings-dialog-body';

  dialog.replaceChildren(head, body);

  mountKidSettingsEditor(body, {
    company: options.company,
    initialBankAccountId: options.bankAccountId,
    nextDocumentNumber: options.nextDocumentNumber,
    prefix: options.prefix,
    issueDate: options.issueDate,
    mode: 'dialog',
    showGuideLink: options.showGuideLink ?? true,
    showManageAccountsLink: options.showManageAccountsLink ?? true,
    closeOnSave: true,
    onClose: closeCurrentDialog,
    onSaved: async (savedCompany, updatedAccountId) => {
      if (dialogOpenSeq !== myDialogSeq) return;
      await options.onSaved?.(savedCompany, updatedAccountId);
    },
  });

  if (!dialog.open) {
    dialog.showModal();
  }
}
