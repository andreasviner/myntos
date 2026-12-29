/**
 * Shared mutable page state, widget handles, and cross-module action registry for /faktura/.
 */
import type {
  BookingContextChoice,
  ChangeInvoiceDatePreview,
  Company,
  EhfSending,
  Faktura,
  FakturaCatalogue,
  FakturaDraft,
  FakturaPayload,
  InvoiceAttachmentSummary,
  InvoiceNumberSeries,
  KiLevel,
  LinePayload,
  Party,
  PdfStyle,
  PeppolStanding,
  Product,
  RecurringInvoice,
  RegisteredUnit,
  ReminderOverview,
  SalesTaxOption,
  TimeProject,
  Violation,
} from '../api';
import type { PartyContact } from '../api_erp';
import {
  DEFAULT_FAKTURA_FILTER,
  DEFAULT_FAKTURA_SORT,
  type FakturaFilterState,
  type FakturaSortState,
} from '../faktura-filter';
import type { FillableField } from '../invoice-proposal';
import type { KiHandoff } from '../kirouter';
import type { mountKiInputs } from '../kiinput';
import type { mountCompanyEmailStylePicker } from '../emailstyle';
import type { mountLogoLayoutPicker } from '../logolayout';
import type { KidSettingsController } from '../ocr_kid_settings';
import type { mountCompanyPdfStylePicker, wirePdfStylePreview } from '../pdfstyle';
import type { Delivery, ExternalReceivingState } from '../peppol';
import type { bindDocumentSpellcheck } from '../spellcheck';
import type { BuyerDraft } from './buyer_fields';
import { emptyBuyerDraft } from './buyer_fields';
import type { FakturaDom } from './dom';

export interface BuyerOptionItem {
  kind: 'party' | 'unit';
  party?: Party;
  unit?: RegisteredUnit;
}

export interface PdfPreviewHandle {
  load: (documentId: number, title: string) => void;
  clear: () => void;
}

export type FakturaTab = 'ny' | 'fakturaer' | 'faste' | 'logo';

export type BuildPayloadResult =
  | { ok: false; message: string; focus: () => void }
  | { ok: true; body: FakturaPayload };

export interface FakturaState {
  inheritedReference: string | null;
  inheritedOrderReference: string | null;
  pendingProposal: FakturaDraft | null;
  lastAiProposal: FakturaDraft | null;
  lastAiPromptText: string;
  aiChoices: BookingContextChoice[];
  buyerEditOpen: boolean;
  buyerSearchOpen: boolean;
  buyerEditedFromSaved: boolean;
  buyerDraft: BuyerDraft;
  draftAttachments: InvoiceAttachmentSummary[];
  pendingAttachments: File[];
  viewingAttachments: Faktura | null;
  viewing: Faktura | null;
  detailPdfOpen: boolean;
  editingDueDate: boolean;
  company: Company;
  catalogue: FakturaCatalogue;
  parties: Party[];
  mayWrite: boolean;
  mayReadBooks: boolean;
  mayWriteBooks: boolean;
  mayRegister: boolean;
  kiOffered: boolean;
  editing: Faktura | null;
  documents: Faktura[];
  peppol: PeppolStanding | null;
  shown: Faktura | null;
  shownDelivery: Delivery;
  reviewDelivery: Delivery;
  deliveryAsk: number;
  registered: RegisteredUnit | null;
  nextKid: string;
  nextDocNumber: string;
  kidManual: boolean;
  kidTouchedByUser: boolean;
  untouched: Partial<Record<FillableField, string>>;
  untouchedPartyId?: string;
  buyerOptions: BuyerOptionItem[];
  buyerActiveIndex: number;
  buyerSearchTimer: ReturnType<typeof setTimeout> | undefined;
  buyerSearchTicket: number;
  partyContactsCompanyId: number | null;
  partyContactsCache: Map<number, PartyContact[]>;
  partyContactsTicket: number;
  externalReceiving: ExternalReceivingState;
  setupReceivingTouched: boolean;
  listFilter: FakturaFilterState;
  listSort: FakturaSortState;
  listLoaded: boolean;
  listLoading: boolean;
  serverSearchDocs: Faktura[] | null;
  listHasMore: boolean;
  serverSearchHasMore: boolean;
  serverSearchTimer: ReturnType<typeof setTimeout> | null;
  serverSearchSeq: number;
  paying: Faktura | null;
  refunding: Faktura | null;
  reminding: Faktura | null;
  reminderOverview: ReminderOverview | null;
  reminderPreviewSeq: number;
  writingOff: Faktura | null;
  crediting: Faktura | null;
  redating: Faktura | null;
  redateTermDays: number;
  redateDueManual: boolean;
  redateDeliveryManual: boolean;
  redateDeliveryFollowedIssue: boolean;
  redatePreviewSeq: number;
  redatePreviewData: ChangeInvoiceDatePreview | null;
  activeProducts: Product[];
  activeProjects: TimeProject[];
  recurringTemplates: RecurringInvoice[];
  editingRecurringId: number | null;
  pendingRecurringHandoff: Extract<KiHandoff, { kind: 'fast_faktura_fyll' }> | null;
  currentLogoDataUrl: string | null;
  currentSeries: InvoiceNumberSeries | null;
  settingsKidController: KidSettingsController | null;
  activeTab: FakturaTab;
}

export interface FakturaWidgets {
  syncSpellcheck: ReturnType<typeof bindDocumentSpellcheck>;
  syncRecurringSpellcheck: ReturnType<typeof bindDocumentSpellcheck>;
  ki: ReturnType<typeof mountKiInputs>;
  previewReview: PdfPreviewHandle;
  previewDone: PdfPreviewHandle;
  previewDetail: PdfPreviewHandle;
  advancedStylePreview: ReturnType<typeof wirePdfStylePreview>;
  settingsPdfStylePicker: ReturnType<typeof mountCompanyPdfStylePicker>;
  settingsEmailStylePicker: ReturnType<typeof mountCompanyEmailStylePicker>;
  logoLayoutPicker: ReturnType<typeof mountLogoLayoutPicker>;
  emailLogoLayoutPicker: ReturnType<typeof mountLogoLayoutPicker>;
  advancedLogoLayoutPicker: ReturnType<typeof mountLogoLayoutPicker>;
}

export interface FakturaActions {
  activateTab: (requested: FakturaTab) => void;
  addLine: (preset?: LinePayload, source?: 'ki') => void;
  addPartyOption: (party: Party) => void;
  buildPayload: () => BuildPayloadResult;
  closeAttachments: () => void;
  closeBuyerResults: () => void;
  closeCredit: () => void;
  closeDetail: () => void;
  closePayment: () => void;
  closeRedate: () => void;
  closeRefund: () => void;
  closeReminder: () => void;
  closeWriteOff: () => void;
  copyFromDocument: (item: Faktura, trigger: HTMLButtonElement, statusTarget: HTMLElement) => Promise<void>;
  defaultTaxCode: () => string;
  discard: (item: Faktura, trigger?: HTMLButtonElement) => Promise<void>;
  efakturaNote: (state: PeppolStanding | null) => string;
  focusActivePanel: (docId: number, panel: HTMLElement, wasCompact: boolean) => void;
  invoiceVatActive: () => boolean;
  kidPayload: () => { payment_reference: string; payment_reference_auto: boolean };
  kontoPayload: () => { bank_account_id?: number };
  linesAreBlank: () => boolean;
  loadIntoForm: (document_: Faktura) => void;
  lookupBuyerOrgnr: (rawOrgnr: string) => void;
  openDraftReview: (document_: Faktura) => void;
  openAttachments: (item: Faktura) => void;
  openCredit: (item: Faktura) => void;
  openDetail: (item: Faktura) => void;
  openPayment: (item: Faktura) => void;
  openRedate: (item: Faktura) => void;
  openRefund: (item: Faktura) => void;
  openReminder: (item: Faktura) => Promise<void>;
  openWriteOff: (item: Faktura) => void;
  pdfPreview: (name: 'review' | 'done' | 'detail') => PdfPreviewHandle;
  populateRecurringParties: () => void;
  rateFor: (taxCode: string) => number;
  recalculate: () => void;
  renumber: () => void;
  refresh: () => Promise<void>;
  refreshAfterPayment: () => Promise<void>;
  refreshKidPreview: () => Promise<void>;
  refreshLogo: () => Promise<string | null>;
  refreshNumberSeries: () => Promise<void>;
  refreshPending: () => Promise<void>;
  refreshRecurring: () => Promise<void>;
  registerBuyer: () => Promise<void>;
  render: (allDocs: Faktura[]) => void;
  renderDetail: (item: Faktura) => void;
  renderDone: (issued: Faktura, how: Delivery, sending: boolean) => void;
  renderDoneSending: (issued: Faktura) => void;
  renderDraftAttachments: () => void;
  renderKid: () => void;
  renderKontoer: () => void;
  renderProductPickers: () => void;
  renderReadOnlyAttachmentList: (target: HTMLUListElement, doc: Faktura, items: InvoiceAttachmentSummary[], onDelete?: (att: InvoiceAttachmentSummary) => void, statusTarget?: HTMLElement | null) => void;
  renderReview: (saved: Faktura, violations: Violation[], options?: { fromKi?: boolean }) => void;
  renderSeriesKidSummary: () => void;
  renderSetupCard: () => void;
  requestProposal: (explicitLevel?: KiLevel) => Promise<void>;
  resetForm: () => void;
  resetRecurringForm: () => void;
  saveDraft: (body: FakturaPayload) => Promise<Faktura>;
  selectKonto: (bankAccountId: number | null) => void;
  selectedBankAccount: () => Company['bank_accounts'][number] | undefined;
  selectedFormPdfStyle: () => PdfStyle;
  sellableTaxOptions: (keep?: string) => SalesTaxOption[];
  sendEhf: (item: Faktura, status: HTMLElement) => Promise<EhfSending | null>;
  setFormPdfStyle: (style: PdfStyle) => void;
  showStep: (step: 'form' | 'review' | 'done') => void;
  syncAdvancedDefaultStyleAction: () => void;
  syncAutoKidForPaymentContext: () => void;
  syncDocumentDiscountUI: () => void;
  syncFxUI: () => void;
  syncInvoiceVatState: () => void;
  syncOpenRowState: () => void;
  syncPrevMonthShortcut: (btn: HTMLButtonElement, onClick: (iso: string) => void) => void;
  transmit: (item: Faktura, status: HTMLElement, lead?: string) => Promise<EhfSending | null>;
  undoPayment: (item: Faktura, voucherId: number, statusTarget?: HTMLParagraphElement, trigger?: HTMLButtonElement) => Promise<void>;
  undoRefund: (item: Faktura, voucherId: number, statusTarget?: HTMLParagraphElement, trigger?: HTMLButtonElement) => Promise<void>;
  unpayInvoice: (item: Faktura, statusTarget: HTMLParagraphElement, trigger?: HTMLButtonElement) => Promise<void>;
  updateAdvancedSummary: () => void;
  updateBuyerContext: () => void;
  updateCopyPrevious: () => void;
  updateEfakturaNote: () => void;
  updateInternalNoteSummary: () => void;
  updateNoteSummary: () => void;
}

export interface FakturaContext {
  dom: FakturaDom;
  state: FakturaState;
  widgets: FakturaWidgets;
  actions: FakturaActions;
}

export function createFakturaState(): FakturaState {
  return {
    inheritedReference: null,
    inheritedOrderReference: null,
    pendingProposal: null,
    lastAiProposal: null,
    lastAiPromptText: '',
    aiChoices: [],
    buyerEditOpen: false,
    buyerSearchOpen: false,
    buyerEditedFromSaved: false,
    buyerDraft: emptyBuyerDraft(),
    draftAttachments: [],
    pendingAttachments: [],
    viewingAttachments: null,
    viewing: null,
    detailPdfOpen: false,
    editingDueDate: false,
    company: undefined as unknown as Company,
    catalogue: undefined as unknown as FakturaCatalogue,
    parties: [],
    mayWrite: false,
    mayReadBooks: false,
    mayWriteBooks: false,
    mayRegister: false,
    kiOffered: false,
    editing: null,
    documents: [],
    peppol: null,
    shown: null,
    shownDelivery: 'pdf',
    reviewDelivery: 'pdf',
    deliveryAsk: 0,
    registered: null,
    nextKid: '',
    nextDocNumber: '',
    kidManual: false,
    kidTouchedByUser: false,
    untouched: {},
    buyerOptions: [],
    buyerActiveIndex: -1,
    buyerSearchTimer: undefined,
    buyerSearchTicket: 0,
    partyContactsCompanyId: null,
    partyContactsCache: new Map<number, PartyContact[]>(),
    partyContactsTicket: 0,
    externalReceiving: 'unknown',
    setupReceivingTouched: false,
    listFilter: { ...DEFAULT_FAKTURA_FILTER },
    listSort: { ...DEFAULT_FAKTURA_SORT },
    listLoaded: false,
    listLoading: false,
    serverSearchDocs: null,
    listHasMore: false,
    serverSearchHasMore: false,
    serverSearchTimer: null,
    serverSearchSeq: 0,
    paying: null,
    refunding: null,
    reminding: null,
    reminderOverview: null,
    reminderPreviewSeq: 0,
    writingOff: null,
    crediting: null,
    redating: null,
    redateTermDays: 14,
    redateDueManual: false,
    redateDeliveryManual: false,
    redateDeliveryFollowedIssue: false,
    redatePreviewSeq: 0,
    redatePreviewData: null,
    activeProducts: [],
    activeProjects: [],
    recurringTemplates: [],
    editingRecurringId: null,
    pendingRecurringHandoff: null,
    currentLogoDataUrl: null,
    currentSeries: null,
    settingsKidController: null,
    activeTab: 'ny',
  };
}
