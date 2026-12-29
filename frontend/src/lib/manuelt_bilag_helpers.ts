import {
  ApiError,
  removeDocument,
  reverseManualVoucher,
  type ManualLine,
  type ManualLineInput,
  type ManualVoucher,
  type ManualVoucherInput,
  type Party,
  type TaxCode,
} from './api';
import {
  formatOreBigInt,
  isZeroDecimal,
  normaliseAmount,
  parseDecimalToOreBigInt,
} from './amount';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from './async_guards';
import {
  buildRemovedAttachmentsDetails,
  downloadAttachmentErrorText,
  removeAttachmentErrorText,
} from './bilag-attachments';
import type { PdfUrlRegistry } from './chatpdf';
import { attachmentPreviewKind, renderAttachmentItem } from './docpreview';
import { setStatus, show, tableCell } from './dom';
export { renderMessageList, tableCell } from './dom';
import { isoDate, kroner, todayIso } from './format';
import { t } from './i18n';
import { fillTaxSelect } from './taxcodes';

/** Format a non-zero decimal string as kroner, or empty string for zero (zero float). */
export function formatNonZeroAmount(value: string): string {
  return isZeroDecimal(value, { emptyIsZero: true }) ? '' : kroner(value);
}

/** Format an editable numeric field value with Norwegian decimal comma, blank for zero. */
export function formatTypedAmount(value: string | undefined): string {
  if (value === undefined || isZeroDecimal(value, { emptyIsZero: true })) return '';
  return value.trim().replace('.', ',');
}

/**
 * Normalise one user-typed manual voucher debit/credit amount without float
 * conversion, collapsing `-0` / `-0,00` / `0,00` cleanly to `'0'`.
 */
export function normaliseManualAmount(raw: string): string | null {
  const norm = normaliseAmount(raw, 2);
  if (norm === null) return null;
  if (isZeroDecimal(norm, { emptyIsZero: true })) return '0';
  return norm;
}

export interface ManualBalanceInputLine {
  debit: string;
  credit: string;
  taxCode?: string | null;
}

export interface ManualBalanceSummary {
  totalDebitOre: bigint;
  totalCreditOre: bigint;
  differenceOre: bigint;
  totalDebit: string;
  totalCredit: string;
  difference: string;
  balanced: boolean;
  hasAnyAmount: boolean;
  hasUnreadable: boolean;
  hasNegative: boolean;
  hasBothSides: boolean;
  hasVatCodes: boolean;
}

/**
 * Exact BigInt øre debit/credit summary for live manual voucher balance display.
 * Zero IEEE-754 floats; `-0` normalizes cleanly to `0n`.
 */
export function summarizeManualLinesBalance(
  lines: readonly ManualBalanceInputLine[],
): ManualBalanceSummary {
  let totalDebitOre = 0n;
  let totalCreditOre = 0n;
  let hasAnyAmount = false;
  let hasUnreadable = false;
  let hasNegative = false;
  let hasBothSides = false;
  let hasVatCodes = false;

  for (const line of lines) {
    if (line.taxCode && line.taxCode.trim() !== '') hasVatCodes = true;
    const rawD = line.debit.trim();
    const rawC = line.credit.trim();
    if (rawD === '' && rawC === '') continue;

    const dNorm = normaliseManualAmount(rawD);
    const cNorm = normaliseManualAmount(rawC);
    if (dNorm === null || cNorm === null) {
      hasUnreadable = true;
      continue;
    }
    const dOre = parseDecimalToOreBigInt(dNorm, { emptyAsZero: true });
    const cOre = parseDecimalToOreBigInt(cNorm, { emptyAsZero: true });
    if (dOre === null || cOre === null) {
      hasUnreadable = true;
      continue;
    }
    if (dOre < 0n || cOre < 0n) hasNegative = true;
    if (dOre !== 0n && cOre !== 0n) hasBothSides = true;
    if (dOre !== 0n || cOre !== 0n) hasAnyAmount = true;
    totalDebitOre += dOre;
    totalCreditOre += cOre;
  }

  const differenceOre = totalDebitOre - totalCreditOre;
  const absDiffOre = differenceOre < 0n ? -differenceOre : differenceOre;
  return {
    totalDebitOre,
    totalCreditOre,
    differenceOre,
    totalDebit: formatOreBigInt(totalDebitOre),
    totalCredit: formatOreBigInt(totalCreditOre),
    difference: formatOreBigInt(absDiffOre),
    balanced:
      hasAnyAmount &&
      !hasUnreadable &&
      !hasNegative &&
      !hasBothSides &&
      differenceOre === 0n,
    hasAnyAmount,
    hasUnreadable,
    hasNegative,
    hasBothSides,
    hasVatCodes,
  };
}

/** Plain-language bilingual status line for the live debit/credit balance bar. */
export function formatManualBalanceText(
  summary: ManualBalanceSummary,
): { text: string; tone: 'ok' | 'warn' | 'error' } | null {
  if (!summary.hasAnyAmount && !summary.hasUnreadable) return null;
  const sums = t(
    `Debet ${kroner(summary.totalDebit)} · Kredit ${kroner(summary.totalCredit)}`,
    `Debit ${kroner(summary.totalDebit)} · Credit ${kroner(summary.totalCredit)}`,
  );
  if (summary.hasUnreadable) {
    return {
      text: `${sums} · ${t('Minst ett beløp kan ikke leses.', 'At least one amount cannot be read.')}`,
      tone: 'error',
    };
  }
  if (summary.hasNegative) {
    return {
      text: `${sums} · ${t('Bruk positive tall og før på motsatt side i stedet for minus.', 'Use positive numbers and enter on the opposite side instead of minus.')}`,
      tone: 'error',
    };
  }
  if (summary.hasBothSides) {
    return {
      text: `${sums} · ${t('Før enten debet eller kredit på hver linje, ikke begge.', 'Enter either debit or credit on each line, not both.')}`,
      tone: 'warn',
    };
  }
  const vatNote = summary.hasVatCodes
    ? t(' (mva-linjer beregnes ved kontroll)', ' (VAT lines are calculated on validation)')
    : '';
  if (summary.differenceOre === 0n) {
    return {
      text: `${sums} · ${t('I balanse', 'Balanced')}${vatNote}`,
      tone: 'ok',
    };
  }
  return {
    text: `${sums} · ${t(`Differanse ${kroner(summary.difference)}`, `Difference ${kroner(summary.difference)}`)}${vatNote}`,
    tone: 'warn',
  };
}

/** Create one text input for a manual voucher line row. */
export function createLineInput(
  className: string,
  value: string,
  label: string,
): HTMLInputElement {
  const node = document.createElement('input');
  node.type = 'text';
  node.className = className;
  node.value = value;
  node.setAttribute('aria-label', label);
  if (className === 'debit' || className === 'credit') node.inputMode = 'decimal';
  if (className === 'account') {
    node.setAttribute('list', 'accounts');
    node.maxLength = 32;
  }
  if (className === 'description') node.maxLength = 255;
  return node;
}

/** Default voucher date for ``year``: today in the current calendar year, else Dec 31. */
export function defaultManualVoucherDate(year: number): string {
  const today = todayIso();
  return today.startsWith(`${year}-`) ? today : `${year}-12-31`;
}

/** Clamp the initial selected year up to the company's first open financial year when needed. */
export function resolveInitialFinancialYear(
  currentYear: number,
  firstFinancialYear: number | null | undefined,
): number {
  if (firstFinancialYear != null && currentYear < firstFinancialYear) {
    return firstFinancialYear;
  }
  return currentYear;
}

/** Format an account number and description for a manual voucher line. */
export function formatManualAccountText(line: ManualLine): string {
  if (line.account_number === '') return t('(mangler konto)', '(missing account)');
  return `${line.account_number} ${line.account_description ?? t('(ukjent konto)', '(unknown account)')}`;
}

/** Describe reversal and correction links for one manual voucher in a year list. */
export function manualVoucherLinkText(
  entry: ManualVoucher,
  entries: readonly ManualVoucher[],
): string {
  const numberOf = (id: number | null): string => {
    if (id === null) return '';
    const found = entries.find((item) => item.id === id);
    return found === undefined
      ? t('et bilag i et annet år', 'a voucher in another year')
      : t(`bilag ${found.voucher_no}`, `voucher ${found.voucher_no}`);
  };
  if (entry.is_reversal) {
    const ref = numberOf(entry.reverses_id);
    return t(`Reverserer ${ref}.`, `Reverses ${ref}.`);
  }
  const parts: string[] = [];
  if (entry.corrects_id !== null) {
    const ref = numberOf(entry.corrects_id);
    parts.push(t(`Retter ${ref}.`, `Corrects ${ref}.`));
  }
  if (entry.corrected_by_id !== null) {
    const ref = numberOf(entry.corrected_by_id);
    parts.push(t(`Rettet med ${ref}.`, `Corrected by ${ref}.`));
  } else if (entry.reversed_by_id !== null) {
    const ref = numberOf(entry.reversed_by_id);
    parts.push(t(`Reversert med ${ref}.`, `Reversed by ${ref}.`));
  }
  return parts.join(' ');
}

/** Render the posted debit/credit table for one manual voucher. */
export function buildManualEntryTable(entry: ManualVoucher): HTMLTableElement {
  const table = document.createElement('table');
  const head = document.createElement('tr');
  for (const [text, numeric] of [
    [t('Konto', 'Account'), false],
    [t('Tekst', 'Text'), false],
    [t('Kunde/leverandør', 'Customer/supplier'), false],
    [t('Debet', 'Debit'), true],
    [t('Kredit', 'Credit'), true],
  ] as const) {
    const th = document.createElement('th');
    th.textContent = text;
    if (numeric) th.className = 'num';
    head.append(th);
  }
  const thead = document.createElement('thead');
  thead.append(head);
  const body = document.createElement('tbody');
  for (const line of entry.lines) {
    const tr = document.createElement('tr');
    tr.append(
      tableCell(formatManualAccountText(line)),
      tableCell(line.description),
      tableCell(line.party_name ?? ''),
      tableCell(formatNonZeroAmount(line.debit), true),
      tableCell(formatNonZeroAmount(line.credit), true),
    );
    body.append(tr);
  }
  table.append(thead, body);
  return table;
}

/** Render one line in the manual voucher pre-posting review table. */
export function buildManualReviewRow(line: ManualLine): HTMLTableRowElement {
  const tr = document.createElement('tr');
  // Mva-linjene lager Myntos selv; de merkes så ingen tror de må skrives inn.
  const text = line.generated ? `${line.description} (mva, lagt til av Myntos)` : line.description;
  tr.append(
    tableCell(formatManualAccountText(line)),
    tableCell(text),
    tableCell(line.party_name ?? ''),
    tableCell(line.tax_code ?? ''),
    tableCell(formatNonZeroAmount(line.debit), true),
    tableCell(formatNonZeroAmount(line.credit), true),
  );
  return tr;
}

/** Build the counterparty dropdown for a manual voucher line row. */
export function buildManualPartySelect(
  parties: readonly Party[],
  selected: number | null,
): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'party';
  select.setAttribute('aria-label', 'Kunde/leverandør');
  const none = document.createElement('option');
  none.value = '';
  none.textContent = 'Ingen';
  select.append(none);
  for (const party of parties) {
    const option = document.createElement('option');
    option.value = String(party.id);
    option.textContent = `${party.name} (${party.party_type === 'kunde' ? 'kunde' : 'leverandør'})`;
    option.dataset.noTranslate = '';
    option.selected = party.id === selected;
    select.append(option);
  }
  return select;
}

/** Build the VAT code dropdown for a manual voucher line row, preserving legacy codes. */
export function buildManualTaxSelect(
  taxCodes: readonly TaxCode[],
  selected: string | null,
): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'tax';
  select.setAttribute('aria-label', 'Mva-kode');
  const codes = [...taxCodes];
  // Et bilag som rettes kan ha en kode som ikke tilbys i dag. Den vises
  // likevel, så rettingen ikke stille fjerner mva; kontrollen sier fra.
  if (selected !== null && !codes.some((code) => code.code === selected)) {
    codes.push({ code: selected, description: '', rate_percent: '' });
  }
  // Gruppert, men ikke snevret inn: en linje her har en konto og ingen type,
  // så siden av handelen er ikke kjent.
  fillTaxSelect(select, codes);
  const none = document.createElement('option');
  none.value = '';
  none.textContent = 'Ingen';
  select.prepend(none);
  select.value = selected ?? '';
  return select;
}

/** Build one editable manual voucher line row. */
export function createManualLineRow(options: {
  parties: readonly Party[];
  taxCodes: readonly TaxCode[];
  line?: Partial<ManualLineInput>;
  onRemove?: () => void;
}): HTMLTableRowElement {
  const { parties, taxCodes, line, onRemove } = options;
  const tr = document.createElement('tr');
  // Dimensjonene skjemaet ikke viser, følger linjen gjennom en retting.
  tr.dataset.dimensions = JSON.stringify(line?.dimension_value_ids ?? []);
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn btn-ghost btn-small';
  remove.textContent = 'Fjern';
  remove.addEventListener('click', () => {
    tr.remove();
    onRemove?.();
  });
  const parts: HTMLElement[] = [
    createLineInput('account', line?.account_number ?? '', 'Konto'),
    createLineInput('description', line?.description ?? '', 'Tekst'),
    buildManualPartySelect(parties, line?.party_id ?? null),
    buildManualTaxSelect(taxCodes, line?.tax_code ?? null),
    createLineInput('debit', formatTypedAmount(line?.debit), 'Debet'),
    createLineInput('credit', formatTypedAmount(line?.credit), 'Kredit'),
    remove,
  ];
  for (const part of parts) {
    const td = document.createElement('td');
    td.append(part);
    tr.append(td);
  }
  return tr;
}

/** Read DOM row elements into balance input lines for live BigInt øre checking. */
export function readManualBalanceRows(tbody: ParentNode): ManualBalanceInputLine[] {
  return [...tbody.querySelectorAll('tr')].map((tr) => ({
    debit: tr.querySelector<HTMLInputElement>('.debit')?.value ?? '',
    credit: tr.querySelector<HTMLInputElement>('.credit')?.value ?? '',
    taxCode: tr.querySelector<HTMLSelectElement>('.tax')?.value ?? null,
  }));
}

/** Parse the manual voucher form rows into a canonical API payload or error string. */
export function collectManualVoucherInput(
  tbody: ParentNode,
  occurredOn: string,
  description: string,
  explanation: string,
): ManualVoucherInput | string {
  const lines: ManualLineInput[] = [];
  for (const [index, tr] of [...tbody.querySelectorAll('tr')].entries()) {
    const readVal = (selector: string): string =>
      tr.querySelector<HTMLInputElement>(selector)?.value.trim() ?? '';
    const account = readVal('.account');
    const debit = normaliseManualAmount(readVal('.debit'));
    const credit = normaliseManualAmount(readVal('.credit'));
    if (account === '' && debit === '0' && credit === '0') continue;
    if (debit === null || credit === null) return `Beløpet på linje ${index + 1} kan ikke leses.`;
    const party = tr.querySelector<HTMLSelectElement>('.party')?.value ?? '';
    const tax = tr.querySelector<HTMLSelectElement>('.tax')?.value ?? '';
    let dimensionIds: number[] = [];
    try {
      const parsed: unknown = JSON.parse((tr as HTMLElement).dataset.dimensions ?? '[]');
      if (Array.isArray(parsed)) {
        dimensionIds = parsed.filter((id): id is number => typeof id === 'number');
      }
    } catch {
      dimensionIds = [];
    }
    lines.push({
      account_number: account,
      debit,
      credit,
      description: readVal('.description') || null,
      party_id: party === '' ? null : Number(party),
      tax_code: tax === '' ? null : tax,
      dimension_value_ids: dimensionIds,
    });
  }
  if (occurredOn === '') return 'Velg en dato.';
  return {
    occurred_on: occurredOn,
    description: description.trim(),
    explanation: explanation.trim(),
    lines,
  };
}

/** Populate the account autocomplete datalist with active chart accounts. */
export function populateManualAccountsDatalist(
  datalist: HTMLElement,
  accounts: readonly { number: string; description: string; is_active: boolean }[],
): void {
  datalist.replaceChildren(
    ...accounts
      .filter((account) => account.is_active)
      .map((account) => {
        const option = document.createElement('option');
        option.value = account.number;
        option.textContent = `${account.number} ${account.description}`;
        return option;
      }),
  );
}

export interface ManualEntryCardDeps {
  companyId: number;
  entries: readonly ManualVoucher[];
  focusedEntryId: number | null;
  mayWrite: boolean;
  closed: boolean;
  canWriteNow: () => boolean;
  previewUrls: PdfUrlRegistry;
  pageStatus: HTMLParagraphElement;
  listStatus: HTMLParagraphElement;
  reload: () => Promise<unknown>;
  attachFiles: (voucherId: number, files: File[], progress: (text: string) => void) => Promise<string[]>;
  onCorrect: (entry: ManualVoucher) => void;
}

function buildManualReverseForm(
  entry: ManualVoucher,
  status: HTMLParagraphElement,
  deps: Pick<ManualEntryCardDeps, 'companyId' | 'canWriteNow' | 'reload' | 'pageStatus'>,
): HTMLElement {
  const form = document.createElement('div');
  form.className = 'reverse-form';
  form.hidden = true;
  const label = document.createElement('label');
  label.className = 'field';
  const span = document.createElement('span');
  span.textContent = 'Begrunnelse for reverseringen';
  const reason = document.createElement('textarea');
  reason.rows = 2;
  reason.maxLength = 4000;
  const hint = document.createElement('span');
  hint.className = 'field-hint';
  hint.textContent =
    'Bilaget blir stående, og et speilvendt bilag føres i samme periode. Er bare beløpet eller kontoen feil, bruk «Rett» i stedet.';
  label.append(span, reason, hint);
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn btn-primary btn-small';
  button.textContent = 'Reverser bilaget';
  button.addEventListener('click', () => {
    if (button.disabled || !deps.canWriteNow()) return;
    button.disabled = true;
    setStatus(status, '');
    reverseManualVoucher(deps.companyId, entry.id, reason.value.trim())
      .then((reversal) =>
        refreshAfterWrite(
          deps.reload,
          deps.pageStatus,
          `Bilag ${entry.voucher_no} er reversert med bilag ${reversal.voucher_no}.`,
        ),
      )
      .catch((error: unknown) => {
        button.disabled = false;
        setStatus(
          status,
          error instanceof ApiError ? error.message : 'Vi fikk ikke reversert bilaget.',
        );
      });
  });
  const actions = document.createElement('div');
  actions.className = 'actions';
  actions.append(button);
  form.append(label, actions);
  return form;
}

function buildManualAttachInput(
  entry: ManualVoucher,
  status: HTMLParagraphElement,
  deps: Pick<ManualEntryCardDeps, 'canWriteNow' | 'attachFiles' | 'reload' | 'listStatus'>,
): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = 'btn btn-ghost btn-small';
  label.textContent = 'Legg ved dokumenter';
  const picker = document.createElement('input');
  picker.type = 'file';
  picker.multiple = true;
  picker.accept = 'application/pdf,image/*';
  picker.className = 'visually-hidden';
  picker.addEventListener('change', () => {
    if (picker.disabled || !deps.canWriteNow()) return;
    const files = [...(picker.files ?? [])];
    picker.value = '';
    if (files.length === 0) return;
    picker.disabled = true;
    deps
      .attachFiles(entry.id, files, (text) => setStatus(status, text, 'ok'))
      .then(async (rejected) => {
        const msg =
          rejected.length === 0
            ? `Lagt ved bilag ${entry.voucher_no}.`
            : `Disse ble ikke lagret: ${rejected.join(', ')}.`;
        const tone = rejected.length === 0 ? 'ok' : 'error';
        setStatus(deps.listStatus, msg, tone);
        await refreshSafely(deps.reload, () =>
          setStatus(deps.listStatus, refreshFailedNotice(msg), tone),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          status,
          error instanceof ApiError ? error.message : 'Vi fikk ikke lastet opp dokumentene.',
        );
      })
      .finally(() => {
        picker.disabled = false;
      });
  });
  label.append(picker);
  return label;
}

/** Build one posted manual voucher card with attachments, reversal form, and upload picker. */
export function buildManualEntryCard(
  entry: ManualVoucher,
  deps: ManualEntryCardDeps,
): HTMLElement {
  const node = document.createElement('article');
  node.id = `bilag-${entry.id}`;
  node.className = deps.focusedEntryId === entry.id ? 'entry entry-focused' : 'entry';
  const title = document.createElement('h3');
  title.textContent = `${entry.voucher_no} · ${isoDate(entry.occurred_on)} · ${entry.description} · ${kroner(entry.total)}`;
  node.append(title);

  const links = manualVoucherLinkText(entry, deps.entries);
  if (links !== '') {
    const p = document.createElement('p');
    p.className = 'muted';
    p.textContent = links;
    node.append(p);
  }
  const why = document.createElement('p');
  const strong = document.createElement('strong');
  strong.textContent = 'Begrunnelse: ';
  why.append(strong, document.createTextNode(entry.explanation ?? '(ingen)'));
  node.append(why);

  const scroll = document.createElement('div');
  scroll.className = 'table-scroll';
  scroll.append(buildManualEntryTable(entry));
  node.append(scroll);

  if (entry.attachments.length > 0) {
    const files = document.createElement('ul');
    files.className = 'files';
    let autoOpened = false;
    for (const attachment of entry.attachments) {
      const shouldAutoOpen =
        deps.focusedEntryId === entry.id &&
        !autoOpened &&
        attachmentPreviewKind(attachment) !== null;
      if (shouldAutoOpen) autoOpened = true;
      files.append(
        renderAttachmentItem({
          companyId: deps.companyId,
          attachment,
          urlRegistry: deps.previewUrls,
          autoOpen: shouldAutoOpen,
          ...(deps.mayWrite
            ? {
                onRemove: async () => {
                  if (!deps.canWriteNow()) return;
                  await removeDocument(deps.companyId, attachment.id);
                  await refreshAfterWrite(
                    deps.reload,
                    deps.listStatus,
                    t(
                      'Vedlegget er fjernet fra bilaget og lagret i revisjonssporet.',
                      'Attachment removed from the voucher and kept in the audit trail.',
                    ),
                  );
                },
                onRemoveError: (error: unknown) => {
                  setStatus(deps.listStatus, removeAttachmentErrorText(error));
                },
              }
            : {}),
        }),
      );
    }
    node.append(files);
  }
  const removed = entry.removed_attachments ?? [];
  if (removed.length > 0) {
    node.append(
      buildRemovedAttachmentsDetails(deps.companyId, removed, {
        onDownloadError: (error: unknown) => {
          setStatus(deps.listStatus, downloadAttachmentErrorText(error));
        },
      }),
    );
  }

  if (!deps.mayWrite || deps.closed) return node;
  const status = document.createElement('p');
  status.className = 'status';
  status.hidden = true;
  const actions = document.createElement('div');
  actions.className = 'actions';
  const standing =
    !entry.is_reversal && entry.reversed_by_id === null && entry.corrected_by_id === null;
  const form = buildManualReverseForm(entry, status, deps);
  if (standing) {
    const correct = document.createElement('button');
    correct.type = 'button';
    correct.className = 'btn btn-ghost btn-small';
    correct.textContent = 'Rett';
    correct.addEventListener('click', () => deps.onCorrect(entry));
    const reverse = document.createElement('button');
    reverse.type = 'button';
    reverse.className = 'btn btn-ghost btn-small';
    reverse.textContent = 'Reverser';
    reverse.addEventListener('click', () => show(form, form.hidden));
    actions.append(correct, reverse);
  }
  actions.append(buildManualAttachInput(entry, status, deps));
  node.append(actions, form, status);
  return node;
}

/** Populate the manual voucher form from a KI chat handoff payload. */
export async function applyManualVoucherPrefill(options: {
  prefill: {
    occurred_on: string | null;
    description: string | null;
    explanation: string | null;
    lines: readonly {
      account_number: string;
      description: string | null;
      debit: string;
      credit: string;
      tax_code: string | null;
    }[];
  };
  currentYear: number;
  switchYear: (targetYear: number) => Promise<boolean>;
  isClosed: () => boolean;
  occurredOnInput: HTMLInputElement;
  descriptionInput: HTMLInputElement;
  explanationInput: HTMLTextAreaElement;
  rows: HTMLTableSectionElement;
  addRow: (line?: Partial<ManualLineInput>) => void;
  formStatus: HTMLParagraphElement;
  formCard: HTMLElement;
}): Promise<void> {
  const { prefill } = options;
  if (prefill.occurred_on !== null) {
    const targetYear = Number(prefill.occurred_on.slice(0, 4));
    if (Number.isInteger(targetYear) && targetYear !== options.currentYear) {
      await options.switchYear(targetYear);
    }
    options.occurredOnInput.value = prefill.occurred_on;
  }
  if (prefill.description !== null) options.descriptionInput.value = prefill.description;
  if (prefill.explanation !== null) options.explanationInput.value = prefill.explanation;
  if (prefill.lines.length > 0 && !options.isClosed()) {
    options.rows.replaceChildren();
    for (const line of prefill.lines) {
      options.addRow({
        account_number: line.account_number,
        description: line.description ?? '',
        debit: line.debit,
        credit: line.credit,
        tax_code: line.tax_code,
      });
    }
    while (options.rows.childElementCount < 2) options.addRow();
  }
  if (
    !options.isClosed() &&
    (prefill.lines.length > 0 || prefill.description !== null || prefill.explanation !== null)
  ) {
    setStatus(
      options.formStatus,
      'Fylt ut fra beskrivelsen din. Kontroller linjene og trykk «Kontroller» før du fører.',
      'ok',
    );
    options.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}
