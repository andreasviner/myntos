import {
  bookIncomingEhfFromBankLine,
  bookIncomingMailFromBankLine,
  createFromBankLine,
  createFromBankLineWithAttachments,
  type BankLine,
  type BankLineKiProposal,
  type CompanyCatalogue,
} from '../api';
import { setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t, translateText } from '../i18n';
import {
  allCatalogueDirectAccounts,
  booksAsForDirectAccount,
  defaultTaxCodeForDirectAccount,
  eligibleDirectAccounts,
  matchingCategoryForAccount,
  mountMottakAccountPicker,
  readRecentDirectAccounts,
  rememberRecentDirectAccount,
  saveMottakDirectAccountPreference,
  type CatalogueAccount,
} from '../mottak_account_picker';
import { isVatActiveOn } from '../oppgjor';
import {
  NON_DEDUCTIBLE_REVERSE_CHARGE_CODES,
  fillTaxSelect,
  narrowTaxSelect,
  reverseChargeHint,
} from '../taxcodes';
import { createLineAttachmentsController } from './line_create_attachments';
import {
  findEntryType,
  getCatalogueForDate,
  message,
  node,
  populatePartySelect,
  proposedDescription,
  readDimensionPickers,
  renderDimensionPickers,
  signed,
  type BankPageContext,
} from './state';
import {
  hasPositiveOpenBalance,
  isSubledgerSettlementType,
  missingSubledgerPartyConfirmMessage,
  populateLineTypeSelect,
  subledgerTargetForType,
  syncSubledgerPartyField,
} from './subledger_settlement';

export interface LineActionControls {
  toggleBtn: HTMLButtonElement;
  menu: HTMLDetailsElement;
  form: HTMLFormElement;
  openWithKiProposal: (proposal: BankLineKiProposal) => void;
}

function createChevronIcon(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'line-menu-icon');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', 'M4 6l4 4 4-4');
  svg.append(path);
  return svg;
}

export function createActionControls(ctx: BankPageContext, line: BankLine): LineActionControls {
  const open = node(
    'button',
    t('Før som nytt bilag', 'Post as new voucher'),
    'btn btn-ghost btn-tiny line-create-toggle',
  );
  open.type = 'button';
  open.setAttribute('aria-expanded', 'false');

  const menu = node('details', undefined, 'line-menu');
  const summary = node('summary', undefined, 'btn btn-ghost btn-tiny line-menu-trigger');
  summary.append(node('span', t('Flere valg', 'More actions')), createChevronIcon());

  const menuList = node('div', undefined, 'line-menu-list');

  const multi = node(
    'button',
    t('Fordel på flere fakturaer', 'Allocate across multiple invoices'),
    'line-menu-item',
  );
  multi.type = 'button';
  multi.addEventListener('click', () => {
    menu.open = false;
    void ctx.actions.openMultiMatchDialog(line);
  });

  const composite = node(
    'button',
    t('Del opp i sammensatt bilag', 'Split into compound voucher'),
    'line-menu-item',
  );
  composite.type = 'button';
  composite.addEventListener('click', () => {
    menu.open = false;
    ctx.actions.openCompositeDialog(line);
  });

  const multiVoucher = node(
    'button',
    t('Koble til eksisterende bilag', 'Link to existing voucher'),
    'line-menu-item',
  );
  multiVoucher.type = 'button';
  multiVoucher.addEventListener('click', () => {
    menu.open = false;
    void ctx.actions.openMultiVoucherDialog(line);
  });

  menuList.append(multi, composite, multiVoucher);

  if (line.connected_account_id && line.bank_reference) {
    const sep = node('div', undefined, 'line-menu-sep');
    sep.setAttribute('role', 'separator');
    const detailsBtn = node('button', t('Bankdetaljer', 'Bank details'), 'line-menu-item');
    detailsBtn.type = 'button';
    detailsBtn.addEventListener('click', () => {
      menu.open = false;
      void ctx.actions.openEntryDetailsDialog(line);
    });
    menuList.append(sep, detailsBtn);
  }

  menu.append(summary, menuList);

  const form = node('form', undefined, 'create-form');
  form.noValidate = true;
  form.hidden = true;

  const typeField = node('div', undefined, 'field account-or-type-field');
  const typeSelectId = `bank-line-type-${line.id}`;
  const accInputId = `bank-line-acc-${line.id}`;
  const accListId = `bank-line-acc-list-${line.id}`;

  const typeHeadRow = node('div', undefined, 'field-head-row');
  const typeLabel = node('label', t('Hva var dette?', 'What was this?'));
  typeLabel.htmlFor = typeSelectId;
  const accountModeBtn = node(
    'button',
    t('Velg konto direkte', 'Choose account directly'),
    'field-inline-action',
  );
  accountModeBtn.type = 'button';
  typeHeadRow.append(typeLabel, accountModeBtn);

  const typeSelect = node('select');
  typeSelect.id = typeSelectId;
  typeSelect.required = true;
  // Bare typer som går samme vei som pengene: en inntektstype på en utbetaling
  // ville ført bilaget baklengs. Backend avviser det uansett.
  populateLineTypeSelect(typeSelect, ctx.catalogue?.types ?? [], line.direction);

  const accountWrap = node('div', undefined, 'account-combo');
  accountWrap.hidden = true;
  const accountInput = node('input');
  accountInput.type = 'text';
  accountInput.id = accInputId;
  accountInput.setAttribute('role', 'combobox');
  accountInput.setAttribute('aria-autocomplete', 'list');
  accountInput.setAttribute('aria-expanded', 'false');
  accountInput.setAttribute('aria-controls', accListId);
  accountInput.placeholder = t(
    'Søk kontonr. eller navn, f.eks. 8079 eller 1500',
    'Search account no. or name, e.g. 8079 or 1500',
  );
  accountInput.autocomplete = 'off';

  const accountToggleBtn = node('button', undefined, 'account-combo-toggle');
  accountToggleBtn.type = 'button';
  accountToggleBtn.setAttribute('aria-label', t('Vis kontoer i kontoplanen', 'Show chart accounts'));
  accountToggleBtn.setAttribute('aria-expanded', 'false');
  accountToggleBtn.tabIndex = -1;
  accountToggleBtn.append(createChevronIcon());

  const accountList = node('ul', undefined, 'account-combo-list');
  accountList.id = accListId;
  accountList.setAttribute('role', 'listbox');
  accountList.setAttribute('aria-label', t('Kontoer i kontoplanen', 'Chart of accounts'));
  accountList.hidden = true;
  accountWrap.append(accountInput, accountToggleBtn, accountList);

  typeField.append(typeHeadRow, typeSelect, accountWrap);

  const note = node('span', '', 'field-hint');
  const vatActiveOnLineDate = isVatActiveOn(ctx.company, line.booking_date);
  let activeLineCatalogue: CompanyCatalogue | null = ctx.catalogue;
  let dateCatalogueLoaded = false;

  const effectiveTypeCode = (): string => {
    if (!ctx.directAccountMode) return typeSelect.value;
    const picked = accountPicker.getSelectedAccount();
    if (picked?.number === '1500') return 'kundefordring_oppgjor';
    if (picked?.number === '2400') return 'leverandorgjeld_oppgjor';
    return '';
  };

  const bankDirectAccountsFor = (cat: CompanyCatalogue | null): CatalogueAccount[] =>
    eligibleDirectAccounts(
      allCatalogueDirectAccounts(cat, { bankDirection: line.direction }),
      { allowIncome: true },
    );

  const accountPicker = mountMottakAccountPicker({
    container: accountWrap,
    input: accountInput,
    toggleBtn: accountToggleBtn,
    listbox: accountList,
    getRecentAccountNumbers: () => readRecentDirectAccounts(ctx.company.id),
    onSelect: () => {
      updateNote();
      delete taxSelect.dataset.userPicked;
      populateLineTaxSelect(activeLineCatalogue, false);
      syncPartyField(true);
    },
  });
  accountPicker.setAccounts(bankDirectAccountsFor(activeLineCatalogue));

  const syncAccountPickerFromCategory = (): void => {
    const entry =
      activeLineCatalogue?.types.find((item) => item.code === typeSelect.value) ??
      findEntryType(ctx, typeSelect.value);
    if (entry !== undefined) {
      accountPicker.selectByNumber(entry.account_number, { silent: true });
    }
  };

  const syncDirectModeUi = (): void => {
    const direct = ctx.directAccountMode;
    show(typeSelect, !direct);
    show(accountWrap, direct);
    typeSelect.required = !direct;
    typeLabel.htmlFor = direct ? accInputId : typeSelectId;
    typeLabel.textContent = direct
      ? t('Konto (NS 4102)', 'Account (NS 4102)')
      : t('Hva var dette?', 'What was this?');
    accountModeBtn.textContent = direct
      ? t('Bruk enkle kategorier', 'Use simple categories')
      : t('Velg konto direkte', 'Choose account directly');
    if (direct && accountPicker.getSelectedAccount() === null) {
      syncAccountPickerFromCategory();
    }
    updateNote();
    populateLineTaxSelect(activeLineCatalogue, Boolean(taxSelect.dataset.userPicked));
    syncPartyField(true);
  };

  accountModeBtn.addEventListener('click', () => {
    const next = !ctx.directAccountMode;
    if (!next) {
      const picked = accountPicker.getSelectedAccount();
      if (picked !== null) {
        if (picked.number === '1500' && line.direction === 'inn') {
          typeSelect.value = 'kundefordring_oppgjor';
        } else if (picked.number === '2400' && line.direction === 'ut') {
          typeSelect.value = 'leverandorgjeld_oppgjor';
        } else {
          const matched = matchingCategoryForAccount(
            picked,
            (activeLineCatalogue?.types ?? []).filter((e) => e.direction === line.direction),
            { isCreditNote: false },
          );
          if (matched !== null) typeSelect.value = matched.code;
        }
      }
    } else {
      syncAccountPickerFromCategory();
    }
    ctx.directAccountMode = next;
    void saveMottakDirectAccountPreference(ctx.user, next);
    document.dispatchEvent(new CustomEvent('myntos:bank-direct-mode'));
    if (next) accountPicker.focus();
  });

  document.addEventListener('myntos:bank-direct-mode', () => {
    if (!form.isConnected) return;
    syncDirectModeUi();
  });

  const taxField = node('label', undefined, 'field');
  const taxSelect = node('select');
  const taxReverseHint = node('span', '', 'field-hint tax-reverse-hint');
  taxReverseHint.hidden = true;
  const subledgerVatHint = node('span', '', 'field-hint');
  subledgerVatHint.hidden = true;
  const vatDateHint = node('span', '', 'field-hint');
  if (
    (ctx.company.vat_registered_from !== null || ctx.company.vat_registered_until !== null) &&
    !vatActiveOnLineDate &&
    (ctx.company.vat_registered || ctx.company.vat_registered_until !== null)
  ) {
    vatDateHint.textContent = t(
      'Selskapet var ikke mva-registrert på denne datoen, så bilaget føres uten mva (kode 0).',
      'The company was not VAT-registered on this date, so the voucher is posted without VAT (code 0).',
    );
    vatDateHint.hidden = false;
  } else {
    vatDateHint.hidden = true;
  }

  const syncLineReverseHint = (): void => {
    const hint = reverseChargeHint(taxSelect.value);
    taxReverseHint.textContent = hint ?? '';
    show(taxReverseHint, hint !== null);
  };

  const populateLineTaxSelect = (cat: CompanyCatalogue | null, keepSelected: boolean): void => {
    const rawCodes = cat?.tax_codes ?? [];
    const effType = effectiveTypeCode();
    const pickedAccount = ctx.directAccountMode ? accountPicker.getSelectedAccount() : null;
    const subledgerTarget = subledgerTargetForType(effType);
    const noVatOnly = subledgerTarget !== null;
    const codes =
      !vatActiveOnLineDate && (cat?.vat_registered ?? false)
        ? rawCodes.filter(
            (code) =>
              code.code === '0' ||
              (ctx.company.orgnr !== null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code.code)),
          )
        : rawCodes;
    const effectiveCodes = codes.length > 0 ? codes : rawCodes;
    const prevTax = taxSelect.value;
    fillTaxSelect(taxSelect, effectiveCodes);
    const entry =
      !ctx.directAccountMode
        ? (cat?.types.find((item) => item.code === typeSelect.value) ??
          findEntryType(ctx, typeSelect.value))
        : undefined;
    const booksAs =
      ctx.directAccountMode && pickedAccount !== null
        ? booksAsForDirectAccount(pickedAccount)
        : (entry?.books_as ?? line.direction);
    narrowTaxSelect(taxSelect, booksAs, noVatOnly);
    const hasOption = (val: string): boolean =>
      Array.from(taxSelect.options).some((opt) => opt.value === val);
    if (noVatOnly) {
      if (hasOption('0')) taxSelect.value = '0';
    } else if (keepSelected && prevTax !== '' && hasOption(prevTax)) {
      taxSelect.value = prevTax;
    } else {
      const preferred = vatActiveOnLineDate
        ? ctx.directAccountMode && pickedAccount !== null && cat !== null
          ? defaultTaxCodeForDirectAccount(pickedAccount, cat, { isCreditNote: false })
          : (entry?.default_tax_code ?? '0')
        : '0';
      if (hasOption(preferred)) {
        taxSelect.value = preferred;
      }
    }
    if (subledgerTarget !== null && vatActiveOnLineDate) {
      subledgerVatHint.textContent =
        subledgerTarget.accountNumber === '1500'
          ? t(
              'Oppgjør mot kundefordringer (1500) føres alltid uten mva (kode 0).',
              'Settlement against accounts receivable (1500) is always posted without VAT (code 0).',
            )
          : t(
              'Oppgjør mot leverandørgjeld (2400) føres alltid uten mva (kode 0).',
              'Settlement against accounts payable (2400) is always posted without VAT (code 0).',
            );
      subledgerVatHint.hidden = false;
    } else {
      subledgerVatHint.hidden = true;
    }
    syncLineReverseHint();
    const visibleOpts = Array.from(taxSelect.options).filter((opt) => !opt.hidden).length;
    show(taxField, vatActiveOnLineDate || !vatDateHint.hidden || visibleOpts > 1);
  };

  const updateNote = (): void => {
    if (ctx.directAccountMode) {
      const picked = accountPicker.getSelectedAccount();
      if (picked?.standard) {
        note.textContent = t(
          'Standard NS 4102-konto (aktiveres automatisk i kontoplanen ved bokføring).',
          'Standard NS 4102 account (activated automatically in the chart of accounts on posting).',
        );
      } else {
        note.textContent = '';
      }
      return;
    }
    const rawNote =
      activeLineCatalogue?.types.find((entry) => entry.code === typeSelect.value)?.note ??
      ctx.catalogue?.types.find((entry) => entry.code === typeSelect.value)?.note ??
      '';
    note.textContent = rawNote ? translateText(rawNote) : '';
  };

  const partyField = node('label', undefined, 'field');
  const partyLabel = node('span', t('Motpart (valgfritt)', 'Party (optional)'));
  const partySelect = node('select');
  const partyBalanceHint = node('span', '', 'field-hint party-balance-hint');
  partyBalanceHint.hidden = true;
  const partyEmptyHint = node('span', '', 'field-hint party-empty-hint');
  partyEmptyHint.hidden = true;
  partyField.append(partyLabel, partySelect, partyBalanceHint, partyEmptyHint);

  const syncPartyField = (repopulateOptions: boolean): void => {
    syncSubledgerPartyField(
      { partyField, partyLabel, partySelect, partyBalanceHint, partyEmptyHint },
      {
        typeCode: effectiveTypeCode(),
        lineAmount: line.amount,
        parties: ctx.parties,
        customerOpenBalances: ctx.customerOpenBalances,
        supplierOpenBalances: ctx.supplierOpenBalances,
        populateAllParties: () =>
          populatePartySelect(ctx, partySelect, t('Ingen motpart', 'No party')),
        repopulateOptions,
      },
    );
  };

  syncDirectModeUi();

  typeSelect.addEventListener('change', () => {
    updateNote();
    delete taxSelect.dataset.userPicked;
    populateLineTaxSelect(activeLineCatalogue, false);
    syncPartyField(true);
  });
  taxSelect.addEventListener('change', () => {
    taxSelect.dataset.userPicked = '1';
    syncLineReverseHint();
  });
  partySelect.addEventListener('change', () => {
    syncPartyField(false);
  });

  typeField.append(note);
  taxField.append(
    node('span', t('Mva-kode', 'VAT code')),
    taxSelect,
    vatDateHint,
    subledgerVatHint,
    taxReverseHint,
  );

  const textField = node('label', undefined, 'field create-desc-field');
  const text = node('input');
  text.type = 'text';
  text.maxLength = 255;
  text.value = proposedDescription(line);
  textField.append(node('span', t('Beskrivelse', 'Description')), text);

  const fieldsGrid = node('div', undefined, 'create-grid');
  fieldsGrid.append(typeField, taxField, partyField, textField);

  const dimWrap = node('div', undefined, 'dim-pickers');
  renderDimensionPickers(ctx, dimWrap, []);

  const fixed = node(
    'p',
    t(
      `Beløp, dato og retning kommer fra banken: ${signed(line)}, ${isoDate(line.booking_date)}.`,
      `Amount, date, and direction come from the bank: ${signed(line)}, ${isoDate(line.booking_date)}.`,
    ),
    'field-hint',
  );
  const submitRow = node('div', undefined, 'create-submit-row');
  const submit = node(
    'button',
    t('Før og avstem', 'Post and reconcile'),
    'btn btn-primary btn-small',
  );
  submit.type = 'submit';
  const cancelBtn = node('button', t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small');
  cancelBtn.type = 'button';
  cancelBtn.addEventListener('click', () => {
    form.hidden = true;
    open.setAttribute('aria-expanded', 'false');
  });
  submitRow.append(submit, cancelBtn);

  const status = node('p', undefined, 'status');
  status.hidden = true;

  const attachments = createLineAttachmentsController({
    ctx,
    line,
    vatActiveOnLineDate,
    typeSelect,
    taxSelect,
    text,
    partySelect,
    status,
    populateLineTaxSelect: (keepTax) => populateLineTaxSelect(activeLineCatalogue, keepTax),
    syncLineReverseHint,
    updateNote,
    syncPartyField,
  });

  form.append(
    attachments.dropzone,
    attachments.mottakRow,
    fieldsGrid,
    dimWrap,
    fixed,
    submitRow,
    status,
  );

  const openForm = (): void => {
    form.hidden = false;
    open.setAttribute('aria-expanded', 'true');
    if (
      !dateCatalogueLoaded &&
      ctx.catalogue !== null &&
      vatActiveOnLineDate !== ctx.catalogue.vat_registered
    ) {
      dateCatalogueLoaded = true;
      void getCatalogueForDate(ctx, line.booking_date)
        .then((dateCat) => {
          activeLineCatalogue = dateCat;
          accountPicker.setAccounts(bankDirectAccountsFor(dateCat));
          populateLineTaxSelect(dateCat, Boolean(taxSelect.dataset.userPicked));
        })
        .catch(() => {
          dateCatalogueLoaded = false;
        });
    }
  };

  open.addEventListener('click', () => {
    if (form.hidden) {
      openForm();
    } else {
      form.hidden = true;
      open.setAttribute('aria-expanded', 'false');
    }
  });

  const openWithKiProposal = (proposal: BankLineKiProposal): void => {
    openForm();
    if (proposal.suggested_ehf_id !== null) {
      attachments.setMottakValue(`ehf:${proposal.suggested_ehf_id}`);
    } else if (proposal.suggested_mail_id !== null) {
      attachments.setMottakValue(`mail:${proposal.suggested_mail_id}`);
    }
    if (
      proposal.type_code &&
      Array.from(typeSelect.options).some((opt) => opt.value === proposal.type_code)
    ) {
      typeSelect.value = proposal.type_code;
      syncAccountPickerFromCategory();
      updateNote();
      delete taxSelect.dataset.userPicked;
      populateLineTaxSelect(activeLineCatalogue, false);
      syncPartyField(true);
    }
    if (
      proposal.tax_code &&
      !isSubledgerSettlementType(effectiveTypeCode()) &&
      Array.from(taxSelect.options).some((opt) => !opt.hidden && opt.value === proposal.tax_code)
    ) {
      taxSelect.value = proposal.tax_code;
      taxSelect.dataset.userPicked = '1';
      syncLineReverseHint();
    }
    if (proposal.description && proposal.description.trim() !== '') {
      text.value = proposal.description.trim().slice(0, 255);
    }
    if (
      proposal.party_id !== null &&
      Array.from(partySelect.options).some((opt) => opt.value === String(proposal.party_id))
    ) {
      partySelect.value = String(proposal.party_id);
      syncPartyField(false);
    }
    typeSelect.focus();
  };

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const desc = text.value.trim();
    const dimIds = readDimensionPickers(dimWrap);
    const chosenParty = partySelect.value ? Number(partySelect.value) : null;
    const directMode = ctx.directAccountMode;
    const pickedAccount = directMode ? accountPicker.getSelectedAccount() : null;
    if (directMode && pickedAccount === null) {
      setStatus(
        status,
        t(
          'Velg en gyldig konto fra kontoplanen før du fører bilaget.',
          'Select a valid account from the chart of accounts before posting.',
        ),
      );
      accountPicker.focus();
      return;
    }

    const effType = effectiveTypeCode();
    const subledgerTarget = subledgerTargetForType(effType);
    if (subledgerTarget !== null && chosenParty === null) {
      const openMap =
        subledgerTarget.partyType === 'kunde'
          ? ctx.customerOpenBalances
          : ctx.supplierOpenBalances;
      if (hasPositiveOpenBalance(openMap)) {
        if (!window.confirm(missingSubledgerPartyConfirmMessage(subledgerTarget.partyType))) {
          partySelect.focus();
          return;
        }
      }
    }
    submit.disabled = true;
    status.hidden = true;
    const isSubledger = isSubledgerSettlementType(effType);
    const basePayload = {
      ...(directMode
        ? { account_number: pickedAccount!.number }
        : { type_code: typeSelect.value }),
      description: desc,
      ...(isSubledger ? { tax_code: '0' } : taxSelect.value ? { tax_code: taxSelect.value } : {}),
      ...(chosenParty !== null ? { party_id: chosenParty } : {}),
      ...(dimIds.length > 0 ? { dimension_value_ids: dimIds } : {}),
    };

    const picked = attachments.getMottakValue();
    const selectedFiles = attachments.getSelectedFiles();
    submit.textContent =
      selectedFiles.length > 0 && picked === ''
        ? t('Fører og laster opp …', 'Posting and uploading …')
        : t('Fører …', 'Posting …');

    void (async () => {
      let shouldRefreshMottak = false;
      try {
        if (picked.startsWith('ehf:')) {
          const ehfId = Number(picked.slice(4));
          await bookIncomingEhfFromBankLine(ctx.company.id, line.id, ehfId, {
            ...basePayload,
            description: desc || null,
            create_supplier: true,
          });
          shouldRefreshMottak = true;
        } else if (picked.startsWith('mail:')) {
          const mailId = Number(picked.slice(5));
          await bookIncomingMailFromBankLine(ctx.company.id, line.id, mailId, {
            ...basePayload,
            description: desc || null,
          });
          shouldRefreshMottak = true;
        } else if (selectedFiles.length > 0) {
          await createFromBankLineWithAttachments(
            ctx.company.id,
            line.id,
            basePayload,
            selectedFiles,
          );
        } else {
          await createFromBankLine(ctx.company.id, line.id, basePayload);
        }
        if (directMode && pickedAccount !== null) {
          rememberRecentDirectAccount(ctx.company.id, pickedAccount.number);
        }
      } catch (error: unknown) {
        submit.disabled = false;
        submit.textContent = t('Før og avstem', 'Post and reconcile');
        setStatus(
          status,
          message(error, t('Vi fikk ikke ført bilaget.', 'Could not post the voucher.')),
        );
        return;
      }
      if (shouldRefreshMottak) {
        await ctx.actions.refreshOpenMottak().catch(() => undefined);
      }
      if (isSubledger) {
        await ctx.actions.refreshSubledgers().catch(() => undefined);
      }
      await ctx.actions.refreshLines();
    })();
  });

  return { toggleBtn: open, menu, form, openWithKiProposal };
}
