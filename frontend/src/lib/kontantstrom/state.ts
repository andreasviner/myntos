import type {
  AttachmentInfo,
  CashFlowEntry,
  CashFlowPaymentMethod,
  CashFlowType,
  Company,
  CompanyCatalogue,
  CompositeEntry,
  Dimension,
  Direction,
  DocumentRead,
  DuplicateDocumentMatch,
  FieldSource,
  InvoiceSuggestion,
  Party,
  SuggestionAnswer,
  SuggestionQuestion,
  Summary,
} from '../api';
import type { FileDuplicateGroup } from '../bilag-duplicates';
import { aiFillLabel, descriptionPlaceholder, formTitleLabel } from '../cashflow-form';
import { createPdfUrlRegistry, type PdfUrlRegistry } from '../chatpdf';
import type { RegisterRow } from '../corrections';
import { el } from '../dom';
import { mountKiInputs, type KiInputs } from '../kiinput';

/**
 * What the file dialogs offer. One string, because the entry form and the
 * per-row control accept the same things and a pair that drifts apart is a
 * dialog that refuses a file the backend would have taken.
 */
export const ATTACHMENT_ACCEPT =
  'application/pdf,.pdf,image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,.png,.jpg,.jpeg,.webp,.gif,.heic,.heif';

/** Hva gruppen med reverseringer heter, i hver sin retning. */
export const REVERSAL_GROUP: Record<Direction, string> = {
  inn: 'Penger tilbake på et kjøp',
  ut: 'Kreditnota til en kunde',
};

/** Prefikset gruppen selv sier, og som derfor ikke skal stå på hver linje. */
export const REVERSAL_PREFIX = /^(?:Refusjon|Kreditnota): /;

/**
 * What each kind of proposal is called next to the field it filled.
 *
 * Three different degrees of confidence, and the user is owed the
 * difference. "Fra bilaget" means the words are printed on the page and we
 * read them. "Foreslått av KI" means Løynd answered and the user decides
 * whether it answered well. "Regnet om" means neither: the document gave a
 * total in another currency and we multiplied it by a published Norges Bank
 * rate, which is the one proposal here that can be checked against a table.
 * "Som sist" is what the books say: the category this counterparty always had.
 */
export const SOURCE_LABEL: Record<FieldSource, string> = {
  dokument: 'Fra bilaget',
  ki: 'Foreslått av KI',
  beregnet: 'Regnet om',
  bank: 'Fra banken',
  tidligere: 'Som sist',
};

export interface LineValues {
  type_code: string;
  gross_amount: string;
  tax_code: string | null;
  account_number?: string | null;
  description?: string | null;
  dimension_value_ids?: number[];
}

export interface KontantstromActions {
  // Split lines & type/tax helpers
  syncPaymentMethodGuard(): void;
  syncReverseChargeHint(): void;
  syncPartialVatVisibility(): void;
  syncRentVatPrompt(): void;
  syncAsWithdrawalHint(): void;
  fillTypes(): void;
  dimensionSelects(holder: HTMLElement, chosen: readonly number[], suffix?: string): void;
  chosenDimensions(holder: ParentNode): number[];
  openSplit(lines?: LineValues[]): void;
  closeSplit(): void;
  readCompositeLineValues(): LineValues[];
  compositeLines(): CompositeEntry['lines'] | string;
  applyType(): void;
  fillAccounts(entry: CashFlowType | undefined): void;
  movement(): Direction | null;
  preferredPartyType(): Party['party_type'];

  // Parties
  partyChoice(): Party | null;
  setPartyText(text: string, party: Party | null): void;
  fillParties(): void;
  showPartyNote(): void;
  chosenParty(): Promise<number | null>;

  // Files & duplicates
  mergeDuplicateMatches(incoming: readonly DuplicateDocumentMatch[]): void;
  refreshDuplicateWarning(): void;
  showFiles(): void;
  clearFile(): void;

  // Suggestions & marks
  markField(name: string, label: string | null, source?: string): void;
  clearMarks(): void;
  openMissingBilagDialog(message: string, mode: 'info' | 'submit'): void;
  applySuggestion(suggestion: InvoiceSuggestion, options?: { keepDescription?: boolean }): void;
  revealFields(): void;
  syncAiFillButton(busy?: boolean): void;
  applyDescriptionPlaceholder(next: string): void;
  describing(busy: boolean): void;
  markUnread(suggestion: InvoiceSuggestion): void;
  markRead(documents: DocumentRead[]): void;
  hideDirectionConfirm(): void;
  showDirectionConfirm(suggestion: InvoiceSuggestion): boolean;

  // AI reading & questions
  offerQuestions(questions: SuggestionQuestion[]): void;
  dropQuestions(): void;
  advance(): void;
  confirmDirection(picked: Direction): Promise<void>;
  readDocuments(options?: { keepDescription?: boolean; bekreftetRetning?: boolean }): Promise<void>;

  // Register
  populateFilterYears(): void;
  populateFilterParties(): void;
  isRegisterFiltered(): boolean;
  loadRegisterPage(append: boolean, freshId?: number): Promise<RegisterRow[]>;
  focusRegisterEntry(voucherId: number): boolean;
  focusHashEntry(): void;

  // Form submit & edit & summary
  renderSummary(summary: Summary, rows: RegisterRow[]): void;
  showPostedReceipt(
    entry: CashFlowEntry,
    options?: { editedVoucherNo?: string | null; uploadedCount?: number },
  ): void;
  hidePostedReceipt(): void;
  beginEdit(entry: CashFlowEntry): void;
  endEdit(): void;
  syncFormLabels(): void;
  fillFromMva(filingId: number): Promise<void>;
  refresh(freshId?: number): Promise<void>;
  submitForm(): void;

  // Bulk import
  setBulkPanelOpen(open: boolean, focusHeading?: boolean): void;

  // Compact booking confirmation card
  syncCompactCard(): void;
  refreshCompactCard(): void;
  openCompactEditor(focusField?: boolean): void;
  hideCompactCard(): void;
  setCompactBusy(label: string | null): void;
}

export interface KontantstromContext {
  // Core DOM elements
  pageStatus: HTMLParagraphElement;
  formStatus: HTMLParagraphElement;
  loading: HTMLDivElement;
  content: HTMLDivElement;
  typeSelect: HTMLSelectElement;
  taxSelect: HTMLSelectElement;
  amountLabelText: HTMLSpanElement;
  paymentMethodSelect: HTMLSelectElement;
  partialVatDetails: HTMLDetailsElement;
  vatAmountInput: HTMLInputElement;
  internalNoteDetails: HTMLDetailsElement;
  internalNoteInput: HTMLTextAreaElement;
  taxReverseHint: HTMLSpanElement;
  accountSelect: HTMLSelectElement;
  partyInput: HTMLInputElement;
  partyToggle: HTMLButtonElement;
  partyList: HTMLUListElement;
  typeNote: HTMLSpanElement;
  form: HTMLFormElement;
  formCard: HTMLDivElement;
  formTitle: HTMLHeadingElement;
  modeSwitch: HTMLDivElement;
  modeSwitchUt: HTMLButtonElement;
  modeSwitchInn: HTMLButtonElement;
  receiptBox: HTMLDivElement;
  receiptTitle: HTMLParagraphElement;
  receiptMeta: HTMLParagraphElement;
  receiptShow: HTMLButtonElement;
  receiptEdit: HTMLButtonElement;
  receiptClose: HTMLButtonElement;
  editingNote: HTMLParagraphElement;
  cancelEdit: HTMLParagraphElement;
  submit: HTMLButtonElement;
  fileInput: HTMLInputElement;
  cameraInput: HTMLInputElement;
  dropzone: HTMLDivElement;
  dropFiles: HTMLUListElement;
  dropMore: HTMLParagraphElement;
  dupWarning: HTMLDivElement;
  dupWarningTitle: HTMLParagraphElement;
  dupWarningList: HTMLUListElement;
  descriptionBox: HTMLTextAreaElement;
  descriptionBusy: HTMLSpanElement;
  aiFillBtn: HTMLButtonElement;
  askBox: HTMLDivElement;
  askTurn: HTMLDivElement;
  askCount: HTMLSpanElement;
  askSource: HTMLSpanElement;
  askText: HTMLParagraphElement;
  askOptions: HTMLDivElement;
  askReply: HTMLDivElement;
  askInput: HTMLInputElement;
  askOther: HTMLButtonElement;
  askSend: HTMLButtonElement;
  askStatus: HTMLParagraphElement;
  directionConfirm: HTMLDivElement;
  directionConfirmText: HTMLParagraphElement;
  directionConfirmInn: HTMLButtonElement;
  directionConfirmUt: HTMLButtonElement;
  reading: HTMLDivElement;
  readingText: HTMLElement;
  readingProgress: HTMLDivElement;
  readingProgressFill: HTMLDivElement;
  readingHint: HTMLParagraphElement;
  warningList: HTMLUListElement;
  missingBilagDialog: HTMLDialogElement;
  missingBilagMessage: HTMLParagraphElement;
  missingBilagAttach: HTMLButtonElement;
  missingBilagClose: HTMLButtonElement;
  missingBilagConfirm: HTMLButtonElement;
  formFields: HTMLDivElement;
  manualRow: HTMLParagraphElement;
  body: HTMLTableSectionElement;
  linesBox: HTMLFieldSetElement;
  lineList: HTMLOListElement;
  linesSum: HTMLParagraphElement;
  splitRow: HTMLParagraphElement;
  dimensionFields: HTMLDivElement;

  // Shared helpers & registries
  ki: KiInputs;
  previewUrls: PdfUrlRegistry;

  // Mutable state
  splitting: boolean;
  splitBySuggestion: boolean;
  splitByAnswer: boolean;
  catalogue: CompanyCatalogue;
  company: Company;
  parties: Party[];
  touched: Set<string>;
  byAnswer: Set<string>;
  mayWrite: boolean;
  marksAuthor: boolean;
  pickedParty: Party | null;
  listed: Party[];
  active: number;
  dimensionList: Dimension[];
  lastSuggestion: InvoiceSuggestion | null;
  lastWarnedReadingKey: string | null;
  bypassMissingBilagOnce: boolean;
  pendingMissingBilagSubmit: boolean;
  chosen: File[];
  fileDigests: WeakMap<File, string | null>;
  duplicateCheckSeq: number;
  duplicateMatches: DuplicateDocumentMatch[];
  duplicateGroups: FileDuplicateGroup[];
  reads: number;
  written: string;
  readWith: string;
  userPromptText: string;
  ownDescription: boolean;
  answers: SuggestionAnswer[];
  readingId: string | null;
  asked: SuggestionQuestion[];
  skipped: Set<string>;
  round: SuggestionQuestion[];
  at: number;
  before: number;
  unsent: boolean;
  sending: boolean;
  shown: SuggestionQuestion | null;
  aiFillBusy: boolean;
  lastAiFillLabel: string;
  lastFormTitle: string;
  lastDescriptionPlaceholder: string;
  pendingDirectionReadingId: string | null;
  directionConfirmed: boolean;
  /** True right after a 1-tap `add_pages` press until the file picker settles. */
  pendingAddPagesReread: boolean;
  entryFocusers: Map<number, () => HTMLTableRowElement>;
  currentRows: RegisterRow[];
  loadedRawEntries: CashFlowEntry[];
  hasMoreEntries: boolean;
  companyHasAnyEntries: boolean;
  bulkVatMode: boolean;
  bulkVatSelected: Set<number>;
  editing: CashFlowEntry | null;
  lastPosted: CashFlowEntry | null;
  lastCreditCardBalance: string;
  compactEditorOpened: boolean;

  actions: KontantstromActions;
}

export function createKontantstromContext(): KontantstromContext {
  const reading = el<HTMLDivElement>('#doc-reading');
  const ctx: KontantstromContext = {
    pageStatus: el<HTMLParagraphElement>('#page-status'),
    formStatus: el<HTMLParagraphElement>('#form-status'),
    loading: el<HTMLDivElement>('#loading'),
    content: el<HTMLDivElement>('#content'),
    typeSelect: el<HTMLSelectElement>('#type-select'),
    taxSelect: el<HTMLSelectElement>('#tax-select'),
    amountLabelText: el<HTMLSpanElement>('#amount-label-text'),
    paymentMethodSelect: el<HTMLSelectElement>('#payment-method-select'),
    partialVatDetails: el<HTMLDetailsElement>('#partial-vat-details'),
    vatAmountInput: el<HTMLInputElement>('#vat-amount-input'),
    internalNoteDetails: el<HTMLDetailsElement>('#internal-note-details'),
    internalNoteInput: el<HTMLTextAreaElement>('#internal-note-input'),
    taxReverseHint: el<HTMLSpanElement>('#tax-reverse-hint'),
    accountSelect: el<HTMLSelectElement>('#account-select'),
    partyInput: el<HTMLInputElement>('#party-input'),
    partyToggle: el<HTMLButtonElement>('#party-toggle'),
    partyList: el<HTMLUListElement>('#party-list'),
    typeNote: el<HTMLSpanElement>('#type-note'),
    form: el<HTMLFormElement>('#entry-form'),
    formCard: el<HTMLDivElement>('#form-card'),
    formTitle: el<HTMLHeadingElement>('#form-title'),
    modeSwitch: el<HTMLDivElement>('#mode-switch'),
    modeSwitchUt: el<HTMLButtonElement>('#mode-switch-ut'),
    modeSwitchInn: el<HTMLButtonElement>('#mode-switch-inn'),
    receiptBox: el<HTMLDivElement>('#posted-receipt'),
    receiptTitle: el<HTMLParagraphElement>('#posted-receipt-title'),
    receiptMeta: el<HTMLParagraphElement>('#posted-receipt-meta'),
    receiptShow: el<HTMLButtonElement>('#posted-receipt-show'),
    receiptEdit: el<HTMLButtonElement>('#posted-receipt-edit'),
    receiptClose: el<HTMLButtonElement>('#posted-receipt-close'),
    editingNote: el<HTMLParagraphElement>('#editing-note'),
    cancelEdit: el<HTMLParagraphElement>('#cancel-edit'),
    submit: el<HTMLButtonElement>('#entry-submit'),
    fileInput: el<HTMLInputElement>('#file-input'),
    cameraInput: el<HTMLInputElement>('#camera-input'),
    dropzone: el<HTMLDivElement>('#dropzone'),
    dropFiles: el<HTMLUListElement>('#drop-files'),
    dropMore: el<HTMLParagraphElement>('#drop-more'),
    dupWarning: el<HTMLDivElement>('#dup-warning'),
    dupWarningTitle: el<HTMLParagraphElement>('#dup-warning-title'),
    dupWarningList: el<HTMLUListElement>('#dup-warning-list'),
    descriptionBox: el<HTMLTextAreaElement>('#description-input'),
    descriptionBusy: el<HTMLSpanElement>('#description-busy'),
    aiFillBtn: el<HTMLButtonElement>('#bilag-ai-fill'),
    askBox: el<HTMLDivElement>('#ask-box'),
    askTurn: el<HTMLDivElement>('#ask-turn'),
    askCount: el<HTMLSpanElement>('#ask-count'),
    askSource: el<HTMLSpanElement>('#ask-source'),
    askText: el<HTMLParagraphElement>('#ask-text'),
    askOptions: el<HTMLDivElement>('#ask-options'),
    askReply: el<HTMLDivElement>('#ask-reply'),
    askInput: el<HTMLInputElement>('#ask-input'),
    askOther: el<HTMLButtonElement>('#ask-other'),
    askSend: el<HTMLButtonElement>('#ask-send'),
    askStatus: el<HTMLParagraphElement>('#ask-status'),
    directionConfirm: el<HTMLDivElement>('#direction-confirm'),
    directionConfirmText: el<HTMLParagraphElement>('#direction-confirm-text'),
    directionConfirmInn: el<HTMLButtonElement>('#direction-confirm-inn'),
    directionConfirmUt: el<HTMLButtonElement>('#direction-confirm-ut'),
    reading,
    /* Oppdater bare tekstlinjen inne i <Loader />, så selve SVG-animasjonen ikke slettes. */
    readingText: reading.querySelector<HTMLElement>('.myntos-loader-text') ?? reading,
    readingProgress: el<HTMLDivElement>('#doc-reading-progress'),
    readingProgressFill: el<HTMLDivElement>('#doc-reading-progress-fill'),
    readingHint: el<HTMLParagraphElement>('#doc-reading-hint'),
    warningList: el<HTMLUListElement>('#doc-warnings'),
    missingBilagDialog: el<HTMLDialogElement>('#missing-bilag-dialog'),
    missingBilagMessage: el<HTMLParagraphElement>('#missing-bilag-message'),
    missingBilagAttach: el<HTMLButtonElement>('#missing-bilag-attach'),
    missingBilagClose: el<HTMLButtonElement>('#missing-bilag-close'),
    missingBilagConfirm: el<HTMLButtonElement>('#missing-bilag-confirm'),
    formFields: el<HTMLDivElement>('#form-fields'),
    manualRow: el<HTMLParagraphElement>('#manual-row'),
    body: el<HTMLTableSectionElement>('#entries'),
    linesBox: el<HTMLFieldSetElement>('#lines'),
    lineList: el<HTMLOListElement>('#line-list'),
    linesSum: el<HTMLParagraphElement>('#lines-sum'),
    splitRow: el<HTMLParagraphElement>('#split-row'),
    dimensionFields: el<HTMLDivElement>('#dimension-fields'),

    ki: mountKiInputs(() => ctx.company.id),
    previewUrls: createPdfUrlRegistry(),

    splitting: false,
    splitBySuggestion: false,
    splitByAnswer: false,
    catalogue: undefined as unknown as CompanyCatalogue,
    company: undefined as unknown as Company,
    parties: [],
    touched: new Set<string>(),
    byAnswer: new Set<string>(),
    mayWrite: false,
    marksAuthor: false,
    pickedParty: null,
    listed: [],
    active: -1,
    dimensionList: [],
    lastSuggestion: null,
    lastWarnedReadingKey: null,
    bypassMissingBilagOnce: false,
    pendingMissingBilagSubmit: false,
    chosen: [],
    fileDigests: new WeakMap<File, string | null>(),
    duplicateCheckSeq: 0,
    duplicateMatches: [],
    duplicateGroups: [],
    reads: 0,
    written: '',
    readWith: '',
    userPromptText: '',
    ownDescription: false,
    answers: [],
    readingId: null,
    asked: [],
    skipped: new Set<string>(),
    round: [],
    at: 0,
    before: 0,
    unsent: false,
    sending: false,
    shown: null,
    aiFillBusy: false,
    lastAiFillLabel: aiFillLabel(false),
    lastFormTitle: formTitleLabel(null, null),
    lastDescriptionPlaceholder: descriptionPlaceholder(null),
    pendingDirectionReadingId: null,
    directionConfirmed: false,
    pendingAddPagesReread: false,
    entryFocusers: new Map<number, () => HTMLTableRowElement>(),
    currentRows: [],
    loadedRawEntries: [],
    hasMoreEntries: false,
    companyHasAnyEntries: false,
    bulkVatMode: false,
    bulkVatSelected: new Set<number>(),
    editing: null,
    lastPosted: null,
    lastCreditCardBalance: '0.00',
    compactEditorOpened: false,

    actions: {} as KontantstromActions,
  };
  return ctx;
}

export function option(value: string, label: string): HTMLOptionElement {
  const node = document.createElement('option');
  node.value = value;
  node.textContent = label;
  return node;
}

/**
 * What to call one attached file, in the two words the badge has room for.
 *
 * The same two the file list above the form uses, so a document is called the
 * same thing before it is filed and after.
 */
export function kindOf(contentType: string): string {
  return contentType.startsWith('image/') ? 'BILDE' : 'PDF';
}

export function cell(value: string, className?: string): HTMLTableCellElement {
  const td = document.createElement('td');
  if (className !== undefined) td.className = className;
  td.textContent = value;
  return td;
}

/** A label that has lost its prefix, given its capital letter back. */
export function capitalised(label: string): string {
  return label.charAt(0).toUpperCase() + label.slice(1);
}

export function paymentMethodLabel(accountNumber: string): string {
  if (accountNumber === '1900') return 'Kontant';
  if (accountNumber === '2385') return 'Kredittkort (2385)';
  return 'Bankkonto';
}

export function paymentMethodOptionLabel(method: CashFlowPaymentMethod): string {
  if (method === 'kontant') return 'Kontant';
  if (method === 'kredittkort') return 'Kredittkort';
  return 'Bankkonto';
}

export function paymentMethodFromAccount(accountNumber: string): CashFlowPaymentMethod {
  if (accountNumber === '1900') return 'kontant';
  if (accountNumber === '2385') return 'kredittkort';
  return 'bank';
}

export function parsePaymentMethod(raw: FormDataEntryValue | null): CashFlowPaymentMethod {
  if (raw === 'kontant') return 'kontant';
  if (raw === 'kredittkort') return 'kredittkort';
  return 'bank';
}

export function supportsPartialVatOverride(
  catalogue: CompanyCatalogue | undefined,
  taxCode: string,
): boolean {
  if (!catalogue || !taxCode) return false;
  const found = catalogue.tax_codes.find((c) => c.code === taxCode);
  if (found === undefined) return false;
  if (Number(found.rate_percent) <= 0) return false;
  if (found.kind === 'omvendt') return false;
  if (found.code === '14' || found.code === '15') return false;
  return true;
}

/** The direction showing, or `null` before the bilag or the user has said. */
export function currentDirection(ctx: KontantstromContext): Direction | null {
  const checked = ctx.form.querySelector<HTMLInputElement>('input[name="direction"]:checked');
  if (checked?.value === 'ut') return 'ut';
  if (checked?.value === 'inn') return 'inn';
  return null;
}

export function selectedType(ctx: KontantstromContext): CashFlowType | undefined {
  return ctx.catalogue.types.find((entry) => entry.code === ctx.typeSelect.value);
}

/** What to call an entry whose description was left empty. */
export function describedByType(ctx: KontantstromContext): string {
  if (ctx.splitting) {
    const first = ctx.lineList.querySelector<HTMLSelectElement>('select.line-type-select');
    const type = ctx.catalogue.types.find((entry) => entry.code === first?.value);
    return type?.label ?? 'Sammensatt bilag';
  }
  return selectedType(ctx)?.label ?? 'Betaling';
}

export function activeDimensions(ctx: KontantstromContext): Dimension[] {
  return ctx.dimensionList.filter(
    (item) => item.is_active && item.values.some((value) => value.is_active),
  );
}

export function setReadingProgress(
  ctx: KontantstromContext,
  step?: number,
  total?: number,
): void {
  if (typeof step === 'number' && typeof total === 'number' && total > 0) {
    const pct = Math.min(100, Math.max(8, Math.round((step / total) * 100)));
    ctx.readingProgressFill.style.width = `${pct}%`;
    ctx.readingProgress.hidden = false;
  } else {
    ctx.readingProgress.hidden = true;
    ctx.readingProgressFill.style.width = '0%';
  }
}

export function resetReadingIndicators(ctx: KontantstromContext): void {
  setReadingProgress(ctx);
  ctx.readingHint.textContent = '';
  ctx.readingHint.hidden = true;
}

export type { AttachmentInfo };
