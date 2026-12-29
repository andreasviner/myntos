import {
  ApiError,
  getCompanyCatalogue,
  type BankLine,
  type BankLineFilter,
  type BankLineKiProposal,
  type BankLineListOptions,
  type BankRuleDirection,
  type BankStatement,
  type CashFlowType,
  type Company,
  type CompanyCatalogue,
  type Dimension,
  type IncomingEhfSummary,
  type IncomingMailSummary,
  type InvoiceSuggestion,
  type Party,
  type User,
} from '../api';
import {
  bankAccountDisplayName,
  bankAccountKindOf,
  formatAccountReference,
} from '../bank_account_kinds';
import { createNode as node, el, show } from '../dom';
import { kroner } from '../format';
import { t, translateText } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import { canInCompany } from '../session';
import { fillTaxSelect } from '../taxcodes';
import type { BankTriageFilter } from './triage_logic';

export const LINES_PAGE_SIZE = 100;
export const LINES_INITIAL_VISIBLE = 10;
export const LINES_VISIBLE_STEP = 20;
export const STATEMENTS_PAGE_SIZE = 50;
export const STATEMENTS_INITIAL_VISIBLE = 10;
export const STATEMENTS_VISIBLE_STEP = 20;

export interface BankPageActions {
  refreshOpenMottak(): Promise<void>;
  refreshSubledgers(): Promise<void>;
  openBlobPreview(
    blobPromise: Promise<Blob | null>,
    fallbackUrl: string,
    title: string,
    filename: string,
  ): Promise<void>;
  incomingEhfSuggestionList(
    line: BankLine,
    items?: BankLine['incoming_ehf_suggestions'],
    collapseOverflow?: boolean,
  ): HTMLElement | null;
  incomingMailSuggestionList(
    line: BankLine,
    items?: BankLine['incoming_mail_suggestions'],
    collapseOverflow?: boolean,
  ): HTMLElement | null;
  refreshLines(options?: {
    append?: boolean;
    resetVisible?: boolean;
    preserveStatus?: boolean;
  }): Promise<void>;
  rerenderLinesOnLangChange(): void;
  updateBatchRulesBar(): void;
  updateLinesPager(): void;
  refreshStatements(append?: boolean): Promise<void>;
  updateStatementsPager(): void;
  updateStatementsSummary(): void;
  syncCsvOnLangChange(): void;
  syncImportDisclosureDefault(): void;
  refreshRules(): Promise<void>;
  updateRulesSummary(): void;
  refreshPsd2Accounts(allowAutoFetch?: boolean): Promise<void>;
  openMultiMatchDialog(line: BankLine, options?: { preselectInvoiceId?: number }): Promise<void>;
  openCompositeDialog(line: BankLine): void;
  openMultiVoucherDialog(line: BankLine): Promise<void>;
  openEntryDetailsDialog(line: BankLine): Promise<void>;
}

export interface BankPageContext {
  pageStatus: HTMLParagraphElement;
  linesStatus: HTMLParagraphElement;
  statementsStatus: HTMLParagraphElement;
  rulesStatus: HTMLParagraphElement;
  ruleFormStatus: HTMLParagraphElement;
  filter: HTMLSelectElement;
  linesSearchInput: HTMLInputElement;
  linesFromInput: HTMLInputElement;
  linesToInput: HTMLInputElement;
  linesAccountSelect: HTMLSelectElement;
  linesFilterResetBtn: HTMLButtonElement;
  linesPager: HTMLDivElement;
  linesPagerInfo: HTMLSpanElement;
  linesMoreBtn: HTMLButtonElement;
  linesAllBtn: HTMLButtonElement;
  linesCountPill: HTMLSpanElement;
  importDetails: HTMLDetailsElement;
  rulesDetails: HTMLDetailsElement;
  rulesCountPill: HTMLSpanElement;
  statementsDetails: HTMLDetailsElement;
  statementsCountPill: HTMLSpanElement;
  statementsPager: HTMLDivElement;
  statementsPagerInfo: HTMLSpanElement;
  statementsMoreBtn: HTMLButtonElement;

  company: Company;
  user: User | null;
  directAccountMode: boolean;
  catalogue: CompanyCatalogue | null;
  catalogueByDate: Map<string, Promise<CompanyCatalogue>>;
  parties: Party[];
  customerOpenBalances: Map<number, string>;
  supplierOpenBalances: Map<number, string>;
  dimensions: Dimension[];
  openIncomingEhfs: IncomingEhfSummary[];
  openIncomingMails: IncomingMailSummary[];
  currentLines: BankLine[];
  triageFilter: BankTriageFilter;
  kiProposals: Map<number, BankLineKiProposal>;
  kiTriageBusy: boolean;
  busyLineIds: Set<number>;
  batchActionBusy: boolean;
  renderAbort: AbortController;
  linesVisibleCount: number;
  linesOffset: number;
  linesHasMore: boolean;
  linesRequestSeq: number;
  linesSearchTimer: number | null;
  currentStatements: BankStatement[];
  statementsVisibleCount: number;
  statementsOffset: number;
  statementsHasMore: boolean;
  hasPsd2Accounts: boolean;
  importDetailsTouchedByUser: boolean;
  rulesCount: number;
  activeRulesCount: number;
  editingRuleId: number | null;

  actions: BankPageActions;
}

export function createBankPageContext(): BankPageContext {
  return {
    pageStatus: el<HTMLParagraphElement>('#page-status'),
    linesStatus: el<HTMLParagraphElement>('#lines-status'),
    statementsStatus: el<HTMLParagraphElement>('#statements-status'),
    rulesStatus: el<HTMLParagraphElement>('#rules-status'),
    ruleFormStatus: el<HTMLParagraphElement>('#rule-form-status'),
    filter: el<HTMLSelectElement>('#filter'),
    linesSearchInput: el<HTMLInputElement>('#lines-search'),
    linesFromInput: el<HTMLInputElement>('#lines-from'),
    linesToInput: el<HTMLInputElement>('#lines-to'),
    linesAccountSelect: el<HTMLSelectElement>('#lines-account'),
    linesFilterResetBtn: el<HTMLButtonElement>('#lines-filter-reset'),
    linesPager: el<HTMLDivElement>('#lines-pager'),
    linesPagerInfo: el<HTMLSpanElement>('#lines-pager-info'),
    linesMoreBtn: el<HTMLButtonElement>('#lines-more-btn'),
    linesAllBtn: el<HTMLButtonElement>('#lines-all-btn'),
    linesCountPill: el<HTMLSpanElement>('#lines-count-pill'),
    importDetails: el<HTMLDetailsElement>('#import-details'),
    rulesDetails: el<HTMLDetailsElement>('#rules-details'),
    rulesCountPill: el<HTMLSpanElement>('#rules-count-pill'),
    statementsDetails: el<HTMLDetailsElement>('#statements-details'),
    statementsCountPill: el<HTMLSpanElement>('#statements-count-pill'),
    statementsPager: el<HTMLDivElement>('#statements-pager'),
    statementsPagerInfo: el<HTMLSpanElement>('#statements-pager-info'),
    statementsMoreBtn: el<HTMLButtonElement>('#statements-more-btn'),

    company: undefined as unknown as Company,
    user: null,
    directAccountMode: false,
    catalogue: null,
    catalogueByDate: new Map<string, Promise<CompanyCatalogue>>(),
    parties: [],
    customerOpenBalances: new Map<number, string>(),
    supplierOpenBalances: new Map<number, string>(),
    dimensions: [],
    openIncomingEhfs: [],
    openIncomingMails: [],
    currentLines: [],
    triageFilter: 'alle',
    kiProposals: new Map<number, BankLineKiProposal>(),
    kiTriageBusy: false,
    busyLineIds: new Set<number>(),
    batchActionBusy: false,
    renderAbort: new AbortController(),
    linesVisibleCount: LINES_INITIAL_VISIBLE,
    linesOffset: 0,
    linesHasMore: false,
    linesRequestSeq: 0,
    linesSearchTimer: null,
    currentStatements: [],
    statementsVisibleCount: STATEMENTS_INITIAL_VISIBLE,
    statementsOffset: 0,
    statementsHasMore: false,
    hasPsd2Accounts: false,
    importDetailsTouchedByUser: false,
    rulesCount: 0,
    activeRulesCount: 0,
    editingRuleId: null,

    actions: {} as BankPageActions,
  };
}

// Spurt der det tegnes, aldri tatt vare på: selskapet på skjermen kan flytte seg.
export function mayRead(ctx: BankPageContext): boolean {
  return ctx.company !== undefined && canInCompany(ctx.company, 'ledger:read');
}

export function mayWrite(ctx: BankPageContext): boolean {
  return ctx.company !== undefined && canInCompany(ctx.company, 'ledger:write');
}

/** Acquire exclusive write lock for one or more bank lines (blocks concurrent double-posts). */
export function lockLineAction(ctx: BankPageContext, lineIds: readonly number[]): boolean {
  if (!mayWrite(ctx) || ctx.batchActionBusy) return false;
  for (const id of lineIds) {
    if (ctx.busyLineIds.has(id)) return false;
  }
  for (const id of lineIds) {
    ctx.busyLineIds.add(id);
  }
  return true;
}

/** Release previously acquired per-line write locks. */
export function unlockLineAction(ctx: BankPageContext, lineIds: readonly number[]): void {
  for (const id of lineIds) {
    ctx.busyLineIds.delete(id);
  }
}

export function formatApiErrorSentence(text: string): string {
  const trimmed = text.trim();
  if (trimmed === '') return '';
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

export function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export { node };

export function signed(line: BankLine): string {
  return (line.direction === 'ut' ? '−' : '+') + kroner(line.amount);
}

export function signedFromDecimal(decimalStr: string): string {
  if (decimalStr.startsWith('-')) return '−' + kroner(decimalStr.slice(1));
  return (decimalStr === '0.00' ? '' : '+') + kroner(decimalStr);
}

export function describe(line: BankLine): string {
  return (
    line.counterparty_name ??
    line.remittance ??
    line.additional_info ??
    t('Uten tekst fra banken', 'No description from bank')
  );
}

// Det banken skrev om bevegelsen, som forslag til beskrivelse på et nytt bilag.
export function proposedDescription(line: BankLine): string {
  return [line.counterparty_name, line.remittance ?? line.additional_info]
    .filter((part): part is string => Boolean(part))
    .join(' – ')
    .slice(0, 255);
}

export function findEntryType(ctx: BankPageContext, code: string): CashFlowType | undefined {
  return ctx.catalogue?.types.find((entry) => entry.code === code);
}

export function getCatalogueForDate(
  ctx: BankPageContext,
  dateIso: string,
): Promise<CompanyCatalogue> {
  if (
    ctx.catalogue !== null &&
    isVatActiveOn(ctx.company, dateIso) === ctx.catalogue.vat_registered
  ) {
    return Promise.resolve(ctx.catalogue);
  }
  const cacheKey = `${ctx.company.id}:${dateIso}`;
  let pending = ctx.catalogueByDate.get(cacheKey);
  if (pending === undefined) {
    pending = getCompanyCatalogue(ctx.company.id, dateIso).catch((error: unknown) => {
      ctx.catalogueByDate.delete(cacheKey);
      throw error;
    });
    ctx.catalogueByDate.set(cacheKey, pending);
  }
  return pending;
}

export function applyKiProposalToLineControls(
  ctx: BankPageContext,
  suggestion: InvoiceSuggestion,
  line: BankLine,
  typeSelect: HTMLSelectElement,
  taxSelect: HTMLSelectElement,
  descInput: HTMLInputElement,
  partySelect: HTMLSelectElement | null,
  refreshTaxForType: (keepTax: boolean) => void,
  syncReverseHint: () => void,
  updateTypeNote?: () => void,
): void {
  if (
    suggestion.type_code &&
    Array.from(typeSelect.options).some((opt) => opt.value === suggestion.type_code)
  ) {
    typeSelect.value = suggestion.type_code;
    updateTypeNote?.();
    refreshTaxForType(false);
  }
  const vatActive = isVatActiveOn(ctx.company, line.booking_date);
  if (
    vatActive &&
    suggestion.tax_code &&
    Array.from(taxSelect.options).some((opt) => opt.value === suggestion.tax_code)
  ) {
    taxSelect.value = suggestion.tax_code;
    taxSelect.dataset.userPicked = '1';
    syncReverseHint();
  }
  if (suggestion.description && suggestion.description.trim() !== '') {
    descInput.value = suggestion.description.trim().slice(0, 255);
  }
  if (
    partySelect !== null &&
    suggestion.party_id !== null &&
    Array.from(partySelect.options).some((opt) => opt.value === String(suggestion.party_id))
  ) {
    partySelect.value = String(suggestion.party_id);
  }
}

export function populateLineDirectionTypes(
  ctx: BankPageContext,
  select: HTMLSelectElement,
  direction: 'inn' | 'ut',
): void {
  select.replaceChildren();
  for (const entry of ctx.catalogue?.types ?? []) {
    if (entry.direction !== direction) continue;
    const option = node('option', translateText(entry.label));
    option.value = entry.code;
    select.append(option);
  }
}

export function populateBankAccountFilter(ctx: BankPageContext): void {
  const accounts = ctx.company.bank_accounts ?? [];
  const prev = ctx.linesAccountSelect.value;
  ctx.linesAccountSelect.replaceChildren();
  const allOpt = node('option', t('Alle kontoer', 'All accounts'));
  allOpt.value = '';
  ctx.linesAccountSelect.append(allOpt);
  for (const acc of accounts) {
    const formatted = formatAccountReference(acc.account, bankAccountKindOf(acc));
    const displayName = bankAccountDisplayName(acc);
    const label = displayName ? `${formatted} (${displayName})` : formatted;
    const opt = node('option', label);
    opt.value = String(acc.id);
    ctx.linesAccountSelect.append(opt);
  }
  if (prev && accounts.some((acc) => String(acc.id) === prev)) {
    ctx.linesAccountSelect.value = prev;
  }
  show(el('#lines-account-wrap'), accounts.length > 1);
}

export function hasActiveLineFilters(ctx: BankPageContext): boolean {
  return Boolean(
    ctx.linesSearchInput.value.trim() ||
      ctx.linesFromInput.value ||
      ctx.linesToInput.value ||
      ctx.linesAccountSelect.value,
  );
}

export function activeLineFilterOptions(ctx: BankPageContext): BankLineListOptions {
  const status = ctx.filter.value as BankLineFilter;
  const sok = ctx.linesSearchInput.value.trim() || null;
  const fra = ctx.linesFromInput.value || null;
  const til = ctx.linesToInput.value || null;
  const bankAccountId = ctx.linesAccountSelect.value ? Number(ctx.linesAccountSelect.value) : null;
  show(ctx.linesFilterResetBtn, Boolean(sok || fra || til || bankAccountId !== null));
  return {
    status,
    fra,
    til,
    bank_account_id: bankAccountId,
    sok,
  };
}

export function populatePartySelect(
  ctx: BankPageContext,
  select: HTMLSelectElement,
  emptyLabel: string,
): void {
  select.replaceChildren();
  const none = node('option', emptyLabel);
  none.value = '';
  select.append(none);
  for (const party of ctx.parties) {
    const role =
      party.party_type === 'kunde' ? t('kunde', 'customer') : t('leverandør', 'supplier');
    const opt = node('option', `${party.name} (${role})`);
    opt.value = String(party.id);
    select.append(opt);
  }
}

export function populateTaxSelectWithDefault(
  ctx: BankPageContext,
  select: HTMLSelectElement,
  defaultLabel: string,
): void {
  fillTaxSelect(select, ctx.catalogue?.tax_codes ?? []);
  const fallback = node('option', defaultLabel);
  fallback.value = '';
  select.prepend(fallback);
  select.value = '';
}

export function populateGroupedTypeSelect(
  ctx: BankPageContext,
  select: HTMLSelectElement,
  directionFilter: BankRuleDirection,
): void {
  select.replaceChildren();
  const types = ctx.catalogue?.types ?? [];
  if (directionFilter !== 'begge') {
    for (const entry of types) {
      if (entry.direction !== directionFilter) continue;
      const opt = node('option', translateText(entry.label));
      opt.value = entry.code;
      select.append(opt);
    }
    return;
  }
  const groups: { dir: 'inn' | 'ut'; label: string }[] = [
    {
      dir: 'inn',
      label: t('Inn på konto (inntekt og innbetaling)', 'Into account (income and incoming payment)'),
    },
    {
      dir: 'ut',
      label: t('Ut fra konto (kostnad og trekk)', 'Out of account (expense and deduction)'),
    },
  ];
  for (const group of groups) {
    const matches = types.filter((entry) => entry.direction === group.dir);
    if (matches.length === 0) continue;
    const optgroup = node('optgroup');
    optgroup.label = group.label;
    for (const entry of matches) {
      const opt = node('option', translateText(entry.label));
      opt.value = entry.code;
      optgroup.append(opt);
    }
    select.append(optgroup);
  }
}

export function activeDimensions(ctx: BankPageContext): Dimension[] {
  return ctx.dimensions.filter(
    (dim) => dim.is_active && dim.values.some((val) => val.is_active),
  );
}

export function renderDimensionPickers(
  ctx: BankPageContext,
  container: HTMLElement,
  selectedIds: readonly number[],
): void {
  container.replaceChildren();
  const active = activeDimensions(ctx);
  show(container, active.length > 0);
  const chosen = new Set(selectedIds);
  for (const dim of active) {
    const label = node('label', undefined, 'field');
    const select = node('select');
    select.dataset.dimensionId = String(dim.id);
    const none = node(
      'option',
      dim.without_label ? translateText(dim.without_label) : t('Ingen', 'None'),
    );
    none.value = '';
    select.append(none);
    for (const val of dim.values) {
      if (!val.is_active) continue;
      const opt = node('option', `${val.value} – ${val.description}`);
      opt.value = String(val.id);
      if (chosen.has(val.id)) opt.selected = true;
      select.append(opt);
    }
    label.append(
      node(
        'span',
        t(`${dim.description} (valgfritt)`, `${translateText(dim.description)} (optional)`),
      ),
      select,
    );
    container.append(label);
  }
}

export function readDimensionPickers(container: HTMLElement): number[] {
  const ids: number[] = [];
  for (const select of container.querySelectorAll<HTMLSelectElement>('select[data-dimension-id]')) {
    if (select.value !== '') ids.push(Number(select.value));
  }
  return ids;
}

export function isLineMatched(line: BankLine): boolean {
  return (
    line.voucher_id !== null ||
    line.matched_vouchers.length > 0 ||
    line.match_kind === 'overforing' ||
    line.match_kind === 'splittet_bilag'
  );
}
