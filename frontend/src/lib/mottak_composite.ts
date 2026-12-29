/**
 * Composite multi-line voucher editor controller for incoming email/uploaded
 * documents on `/innkommende/`.
 *
 * Activated automatically whenever KI proposes 2+ `suggested_lines` (for
 * example import VAT code 14 + freight/handling on a customs bill, or a shop
 * receipt with 15 % and 25 % VAT) or manually via «Del opp i flere linjer».
 * Hides single-line category/amount/tax fields while active so the user never
 * posts a mismatched single-line total.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from './amount';
import type { CashFlowType, CompanyCatalogue, CompositeEntry, Direction } from './api';
import type { CompositeLineDraft } from './composite_lines';
import { show } from './dom';
import { kroner } from './format';
import { t, translateText } from './i18n';
import { netOf } from './lines';
import { amountLabelForTaxCode, fillTaxSelect, narrowTaxSelect } from './taxcodes';

export interface MottakCompositeController {
  isActive(): boolean;
  openWithLines(lines: readonly CompositeLineDraft[]): void;
  openFromSingle(single: { typeCode: string; amount: string; taxCode: string }): void;
  close(): void;
  getDraftLines(): CompositeLineDraft[];
  toPayloadLines(): CompositeEntry['lines'] | string;
  refreshLabels(): void;
}

function createOption(value: string, label: string): HTMLOptionElement {
  const opt = document.createElement('option');
  opt.value = value;
  opt.textContent = label;
  return opt;
}

function populateCompositeTypeSelect(
  select: HTMLSelectElement,
  types: readonly CashFlowType[],
): void {
  const waiting = createOption('', t('Velg kategori', 'Choose category'));
  waiting.disabled = true;
  select.replaceChildren(waiting);

  const groups: [string, CashFlowType[]][] = [
    [
      t('Utgifter og kjøp', 'Expenses and purchases'),
      types.filter((entry) => entry.direction === 'ut' && entry.reverses === null),
    ],
    [
      t('Inntekter og penger inn', 'Income and money in'),
      types.filter((entry) => entry.direction === 'inn' && entry.reverses === null),
    ],
    [
      t('Refusjon og kreditering', 'Refunds and credit notes'),
      types.filter((entry) => entry.reverses !== null),
    ],
  ];

  for (const [label, entries] of groups) {
    if (entries.length === 0) continue;
    const group = document.createElement('optgroup');
    group.label = label;
    for (const entry of entries) {
      group.append(createOption(entry.code, `${translateText(entry.label)} (${entry.account_number})`));
    }
    select.append(group);
  }
  select.value = '';
}

export function createMottakCompositeController(options: {
  container: HTMLElement;
  singleTargetWrap: HTMLElement;
  splitRow: HTMLElement;
  amountField: HTMLElement;
  taxField: HTMLElement;
  taxReverseHint: HTMLElement;
  incomeNote: HTMLElement;
  typeSelect: HTMLSelectElement;
  amountInput: HTMLInputElement;
  getCatalogue: () => CompanyCatalogue | null;
  onChange: () => void;
}): MottakCompositeController {
  let active = false;

  const head = document.createElement('div');
  head.className = 'mail-composite-head';
  const titleEl = document.createElement('p');
  titleEl.className = 'mail-composite-title';
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn-link';
  head.append(titleEl, closeBtn);

  const introEl = document.createElement('p');
  introEl.className = 'mail-composite-intro';

  const listEl = document.createElement('ol');
  listEl.className = 'mail-composite-list';

  const sumEl = document.createElement('p');
  sumEl.className = 'mail-composite-sum';
  sumEl.setAttribute('role', 'status');

  const actionsEl = document.createElement('div');
  actionsEl.className = 'mail-composite-actions';
  const addBtn = document.createElement('button');
  addBtn.type = 'button';
  addBtn.className = 'btn-link';
  actionsEl.append(addBtn);

  options.container.replaceChildren(head, introEl, listEl, sumEl, actionsEl);

  function syncStaticCopy(): void {
    titleEl.textContent = t('Sammensatt bilag (flere linjer)', 'Composite voucher (multiple lines)');
    closeBtn.textContent = t('Tilbake til en linje', 'Back to single line');
    introEl.textContent = t(
      'En linje per post på bilaget, med beløpet inkl. mva slik det står. Utgifter summeres; inntekter eller refusjoner trekkes fra.',
      'One line per item on the document, with amounts incl. VAT as printed. Expenses are added; income or refunds are subtracted.',
    );
    addBtn.textContent = t('+ Legg til linje', '+ Add line');
  }

  function syncVisibility(): void {
    show(options.container, active);
    show(options.singleTargetWrap, !active);
    show(options.splitRow, !active);
    show(options.amountField, !active);
    show(options.taxField, !active);
    if (active) {
      show(options.taxReverseHint, false);
      show(options.incomeNote, false);
    }
    options.typeSelect.required = !active;
    options.amountInput.required = !active;
  }

  function lineElements(): HTMLLIElement[] {
    return [...listEl.querySelectorAll<HTMLLIElement>(':scope > li')];
  }

  function renumberRows(): void {
    lineElements().forEach((li, index) => {
      const badge = li.querySelector<HTMLSpanElement>('.mail-comp-num');
      if (badge !== null) {
        badge.textContent = t(`Linje ${index + 1}`, `Line ${index + 1}`);
      }
      const removeBtn = li.querySelector<HTMLButtonElement>('.mail-comp-remove');
      if (removeBtn !== null) {
        removeBtn.hidden = listEl.childElementCount <= 2;
      }
    });
  }

  function getDraftLines(): CompositeLineDraft[] {
    return lineElements().map((li) => {
      const typeCode = li.querySelector<HTMLSelectElement>('select.mail-comp-type')?.value ?? '';
      const grossAmount = li.querySelector<HTMLInputElement>('input.mail-comp-amount')?.value ?? '';
      const taxCode = li.querySelector<HTMLSelectElement>('select.mail-comp-tax')?.value ?? '';
      const desc = li.querySelector<HTMLInputElement>('input.mail-comp-desc')?.value.trim() ?? '';
      return {
        type_code: typeCode,
        gross_amount: grossAmount,
        tax_code: taxCode || null,
        account_number: li.dataset.accountNumber || null,
        description: desc !== '' ? desc : null,
      };
    });
  }

  function updateSum(): void {
    const catalogue = options.getCatalogue();
    if (!active || catalogue === null) {
      sumEl.textContent = '';
      return;
    }
    const drafts = getDraftLines();
    const net = netOf(
      drafts.map((line) => {
        const entry = catalogue.types.find((c) => c.code === line.type_code);
        return {
          amount: line.gross_amount,
          direction: (entry?.direction ?? null) as Direction | null,
        };
      }),
    );
    if (net.unreadable.length > 0) {
      sumEl.textContent = t(
        `Ugyldig beløp på linje ${net.unreadable.map((i) => i + 1).join(', ')}.`,
        `Invalid amount on line ${net.unreadable.map((i) => i + 1).join(', ')}.`,
      );
      return;
    }
    if (net.direction === null) {
      sumEl.textContent = drafts.some((d) => d.gross_amount.trim() !== '')
        ? t(
            'Linjene går i null. Et bilag må flytte penger inn eller ut.',
            'The lines net to zero. A voucher must move money in or out.',
          )
        : '';
      return;
    }
    sumEl.textContent =
      net.direction === 'inn'
        ? t(`Til sammen ${kroner(net.amount)} inn`, `Total ${kroner(net.amount)} in`)
        : t(`Til sammen ${kroner(net.amount)} ut`, `Total ${kroner(net.amount)} out`);
  }

  function appendLineRow(initial?: CompositeLineDraft): HTMLLIElement {
    const catalogue = options.getCatalogue();
    const li = document.createElement('li');
    li.className = 'mail-composite-item';
    if (initial?.account_number) {
      li.dataset.accountNumber = initial.account_number;
    }

    const rowHead = document.createElement('div');
    rowHead.className = 'mail-composite-item-head';
    const numSpan = document.createElement('span');
    numSpan.className = 'mail-composite-item-num mail-comp-num';
    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-link mail-comp-remove';
    removeBtn.textContent = t('Fjern', 'Remove');
    removeBtn.addEventListener('click', () => {
      li.remove();
      renumberRows();
      updateSum();
      options.onChange();
    });
    rowHead.append(numSpan, removeBtn);

    const typeField = document.createElement('label');
    typeField.className = 'field';
    const typeSpan = document.createElement('span');
    typeSpan.textContent = t('Kategori', 'Category');
    const typeSel = document.createElement('select');
    typeSel.className = 'mail-comp-type';
    if (catalogue !== null) populateCompositeTypeSelect(typeSel, catalogue.types);
    typeField.append(typeSpan, typeSel);

    const grid = document.createElement('div');
    grid.className = 'mail-composite-grid';

    const amountField = document.createElement('label');
    amountField.className = 'field';
    const amountSpan = document.createElement('span');
    amountSpan.textContent = t('Beløp inkl. mva', 'Amount incl. VAT');
    const amountInput = document.createElement('input');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.className = 'mail-comp-amount';
    amountInput.placeholder = '0,00';
    amountField.append(amountSpan, amountInput);

    const taxField = document.createElement('label');
    taxField.className = 'field';
    const taxSpan = document.createElement('span');
    taxSpan.textContent = t('Mva-kode', 'VAT code');
    const taxSel = document.createElement('select');
    taxSel.className = 'mail-comp-tax';
    if (catalogue !== null) fillTaxSelect(taxSel, catalogue.tax_codes);
    taxField.append(taxSpan, taxSel);

    grid.append(amountField, taxField);

    const descField = document.createElement('label');
    descField.className = 'field';
    const descSpan = document.createElement('span');
    descSpan.textContent = t('Linjetekst (valgfritt)', 'Line note (optional)');
    const descInput = document.createElement('input');
    descInput.type = 'text';
    descInput.maxLength = 255;
    descInput.className = 'mail-comp-desc';
    descInput.placeholder = t('F.eks. utlagt innførselsmva eller fortolling', 'E.g. import VAT or customs fee');
    descField.append(descSpan, descInput);

    const syncLineAmountLabel = (): void => {
      amountSpan.textContent = amountLabelForTaxCode(taxSel.value);
    };

    typeSel.addEventListener('change', () => {
      const cat = options.getCatalogue();
      const chosen = cat?.types.find((c) => c.code === typeSel.value);
      if (chosen !== undefined) taxSel.value = chosen.default_tax_code;
      narrowTaxSelect(taxSel, chosen?.books_as ?? null);
      delete li.dataset.accountNumber;
      syncLineAmountLabel();
      updateSum();
      options.onChange();
    });
    amountInput.addEventListener('input', () => {
      updateSum();
      options.onChange();
    });
    taxSel.addEventListener('change', () => {
      syncLineAmountLabel();
      options.onChange();
    });
    descInput.addEventListener('input', () => options.onChange());

    if (initial !== undefined) {
      typeSel.value = initial.type_code;
      const chosen = catalogue?.types.find((c) => c.code === initial.type_code);
      amountInput.value = initial.gross_amount;
      const resolvedTax =
        initial.tax_code !== null && initial.tax_code !== ''
          ? initial.tax_code
          : (chosen?.default_tax_code ?? '');
      if (resolvedTax !== '') taxSel.value = resolvedTax;
      narrowTaxSelect(taxSel, chosen?.books_as ?? null);
      descInput.value = initial.description ?? '';
    }
    syncLineAmountLabel();

    li.append(rowHead, typeField, grid, descField);
    listEl.append(li);
    renumberRows();
    return li;
  }

  function openWithLines(lines: readonly CompositeLineDraft[]): void {
    active = true;
    syncStaticCopy();
    listEl.replaceChildren();
    for (const line of lines) {
      appendLineRow(line);
    }
    while (listEl.childElementCount < 2) {
      appendLineRow();
    }
    syncVisibility();
    updateSum();
    options.onChange();
  }

  function openFromSingle(single: { typeCode: string; amount: string; taxCode: string }): void {
    openWithLines([
      {
        type_code: single.typeCode,
        gross_amount: single.amount,
        tax_code: single.taxCode || null,
      },
      {
        type_code: '',
        gross_amount: '',
        tax_code: null,
      },
    ]);
  }

  function close(): void {
    if (!active) return;
    active = false;
    listEl.replaceChildren();
    sumEl.textContent = '';
    syncVisibility();
    options.onChange();
  }

  function toPayloadLines(): CompositeEntry['lines'] | string {
    const drafts = getDraftLines();
    if (drafts.length < 2) {
      return t(
        'Et sammensatt bilag trenger minst to linjer.',
        'A composite voucher requires at least two lines.',
      );
    }
    const catalogue = options.getCatalogue();
    const out: CompositeEntry['lines'] = [];
    for (const [index, line] of drafts.entries()) {
      if (!line.type_code) {
        return t(`Velg kategori på linje ${index + 1}.`, `Choose a category on line ${index + 1}.`);
      }
      const norm = normaliseAmount(line.gross_amount);
      const ore = norm !== null ? parseDecimalToOreBigInt(norm) : null;
      if (norm === null || ore === null || ore <= 0n) {
        return t(
          `Skriv et beløp større enn null på linje ${index + 1}.`,
          `Enter an amount greater than zero on line ${index + 1}.`,
        );
      }
      const ownAccount = catalogue?.types.find((c) => c.code === line.type_code)?.account_number;
      out.push({
        type_code: line.type_code,
        gross_amount: norm,
        tax_code: line.tax_code,
        account_number:
          line.account_number && line.account_number !== ownAccount ? line.account_number : null,
        description: line.description ?? null,
      });
    }
    return out;
  }

  addBtn.addEventListener('click', () => {
    const row = appendLineRow();
    updateSum();
    options.onChange();
    row.querySelector<HTMLSelectElement>('select.mail-comp-type')?.focus();
  });

  closeBtn.addEventListener('click', () => close());

  syncStaticCopy();
  syncVisibility();

  return {
    isActive: () => active,
    openWithLines,
    openFromSingle,
    close,
    getDraftLines,
    toPayloadLines,
    refreshLabels: () => {
      syncStaticCopy();
      renumberRows();
      updateSum();
    },
  };
}
