/**
 * Entry point and lifecycle wiring for /faktura/.
 */
import {
  ApiError,
  getFaktura,
  getFakturaCatalogue,
  getPeppol,
  listParties,
  listProducts,
  listTimeProjects,
} from '../api';
import { getOpenBankingOverview, syncAllOpenBankingAccounts } from '../api_bank_payments';
import { parseActionHashId } from '../autopost';
import { invoiceEligibleBankAccounts } from '../bank_account_kinds';
import { formatSyncAllSummary, hasSyncablePsd2Account } from '../bank_payments';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { checkCompanyExternalReceiving, completeConfirmAndActivateEhf } from '../ehf-setup';
import { loadSavedFakturaListState } from '../faktura-filter';
import { t } from '../i18n';
import { mountKiInputs } from '../kiinput';
import { consumeKiHandoff } from '../kirouter';
import { clearPendingEhfSetup, needsSetupGate, takePendingEhfSetup } from '../peppol';
import { callbackErrorMessage } from '../providers';
import {
  canInCompany,
  loadSession,
  redirectToLogin,
  setActiveCompany,
} from '../session';
import { bindDocumentSpellcheck } from '../spellcheck';
import { blank, queryFakturaDom, setField } from './dom';
import { addIsoDays, localizedSetupOutcomeSentence } from './labels';
import {
  createFakturaState,
  type FakturaActions,
  type FakturaContext,
  type FakturaWidgets,
} from './state';
import {
  addLine,
  bindLinesEvents,
  buildPayload,
  defaultTaxCode,
  invoiceVatActive,
  rateFor,
  recalculate,
  renumber,
  renderProductPickers,
  sellableTaxOptions,
  syncDocumentDiscountUI,
  syncFxUI,
  syncInvoiceVatState,
} from './lines';
import {
  bindBankKidEvents,
  kidPayload,
  kontoPayload,
  refreshKidPreview,
  renderKid,
  renderKontoer,
  renderSeriesKidSummary,
  selectKonto,
  selectedBankAccount,
  syncAutoKidForPaymentContext,
} from './bank_kid';
import {
  addPartyOption,
  bindCustomerEvents,
  closeBuyerResults,
  lookupBuyerOrgnr,
  registerBuyer,
  updateAdvancedSummary,
  updateBuyerContext,
  updateInternalNoteSummary,
  updateNoteSummary,
} from './customer';
import {
  bindDraftEvents,
  copyFromDocument,
  discard,
  linesAreBlank,
  loadIntoForm,
  openDraftReview,
  requestProposal,
  resetForm,
  save,
  syncPrevMonthShortcut,
  updateCopyPrevious,
} from './draft';
import { getDraftClarifications } from './clarifications';
import { completeProposalFill, showPendingBuyerSuggestion } from './draft_ai';
import {
  bindReviewEvents,
  efakturaNote,
  pdfPreview,
  renderDone,
  renderDoneSending,
  renderReview,
  showStep,
} from './review';
import {
  bindDeliveryEhfEvents,
  refreshPending,
  renderSetupCard,
  sendEhf,
  transmit,
  updateEfakturaNote,
} from './delivery_ehf';
import {
  bindListEvents,
  focusActivePanel,
  refresh,
  render,
  syncOpenRowState,
} from './list';
import {
  bindDetailEvents,
  closeDetail,
  openDetail,
  renderDetail,
} from './detail';
import {
  bindPaymentsEvents,
  closePayment,
  openPayment,
  refreshAfterPayment,
  undoPayment,
  unpayInvoice,
} from './payments';
import {
  bindRefundsEvents,
  closeRefund,
  openRefund,
  undoRefund,
} from './refunds';
import {
  bindAttachmentsEvents,
  closeAttachments,
  openAttachments,
  renderDraftAttachments,
  renderReadOnlyAttachmentList,
} from './attachments';
import {
  bindRemindersWriteoffEvents,
  closeReminder,
  closeWriteOff,
  openReminder,
  openWriteOff,
} from './reminders_writeoff';
import {
  bindCreditRedateEvents,
  closeCredit,
  closeRedate,
  openCredit,
  openRedate,
} from './credit_redate';
import {
  activateTab,
  bindSettingsLogoEvents,
  createSettingsWidgets,
  openSettingsAccordion,
  paintSettingsSummaryLogoAndStyle,
  refreshLogo,
  refreshNumberSeries,
  selectedFormPdfStyle,
  setFormPdfStyle,
  syncAdvancedDefaultStyleAction,
} from './settings_logo';
import {
  applyRecurringAiDraft,
  bindRecurringEvents,
  isRecurringSetupReady,
  populateRecurringParties,
  refreshRecurring,
  requestRecurringAiProposal,
  resetRecurringForm,
  syncRecurringGateUI,
  syncRecurringSettingsUI,
} from './recurring';

export function initFakturaPage(): void {
  const dom = queryFakturaDom();
  const state = createFakturaState();
  const actions = {} as FakturaActions;
  const widgets = {} as FakturaWidgets;
  const ctx: FakturaContext = { dom, state, actions, widgets };

  Object.assign(actions, {
    activateTab: (...args) => activateTab(ctx, ...args),
    addLine: (...args) => addLine(ctx, ...args),
    addPartyOption: (...args) => addPartyOption(ctx, ...args),
    buildPayload: (...args) => buildPayload(ctx, ...args),
    closeAttachments: (...args) => closeAttachments(ctx, ...args),
    closeBuyerResults: (...args) => closeBuyerResults(ctx, ...args),
    closeCredit: (...args) => closeCredit(ctx, ...args),
    closeDetail: (...args) => closeDetail(ctx, ...args),
    closePayment: (...args) => closePayment(ctx, ...args),
    closeRedate: (...args) => closeRedate(ctx, ...args),
    closeRefund: (...args) => closeRefund(ctx, ...args),
    closeReminder: (...args) => closeReminder(ctx, ...args),
    closeWriteOff: (...args) => closeWriteOff(ctx, ...args),
    copyFromDocument: (...args) => copyFromDocument(ctx, ...args),
    defaultTaxCode: (...args) => defaultTaxCode(ctx, ...args),
    discard: (...args) => discard(ctx, ...args),
    efakturaNote: (...args) => efakturaNote(ctx, ...args),
    focusActivePanel: (...args) => focusActivePanel(ctx, ...args),
    invoiceVatActive: (...args) => invoiceVatActive(ctx, ...args),
    kidPayload: (...args) => kidPayload(ctx, ...args),
    kontoPayload: (...args) => kontoPayload(ctx, ...args),
    linesAreBlank: (...args) => linesAreBlank(ctx, ...args),
    loadIntoForm: (...args) => loadIntoForm(ctx, ...args),
    lookupBuyerOrgnr: (...args) => lookupBuyerOrgnr(ctx, ...args),
    openDraftReview: (...args) => openDraftReview(ctx, ...args),
    openAttachments: (...args) => openAttachments(ctx, ...args),
    openCredit: (...args) => openCredit(ctx, ...args),
    openDetail: (...args) => openDetail(ctx, ...args),
    openPayment: (...args) => openPayment(ctx, ...args),
    openRedate: (...args) => openRedate(ctx, ...args),
    openRefund: (...args) => openRefund(ctx, ...args),
    openReminder: (...args) => openReminder(ctx, ...args),
    openWriteOff: (...args) => openWriteOff(ctx, ...args),
    pdfPreview: (...args) => pdfPreview(ctx, ...args),
    populateRecurringParties: (...args) => populateRecurringParties(ctx, ...args),
    rateFor: (...args) => rateFor(ctx, ...args),
    recalculate: (...args) => recalculate(ctx, ...args),
    renumber: (...args) => renumber(ctx, ...args),
    refresh: (...args) => refresh(ctx, ...args),
    refreshAfterPayment: (...args) => refreshAfterPayment(ctx, ...args),
    refreshKidPreview: (...args) => refreshKidPreview(ctx, ...args),
    refreshLogo: (...args) => refreshLogo(ctx, ...args),
    refreshNumberSeries: (...args) => refreshNumberSeries(ctx, ...args),
    refreshPending: (...args) => refreshPending(ctx, ...args),
    refreshRecurring: (...args) => refreshRecurring(ctx, ...args),
    registerBuyer: (...args) => registerBuyer(ctx, ...args),
    render: (...args) => render(ctx, ...args),
    renderDetail: (...args) => renderDetail(ctx, ...args),
    renderDone: (...args) => renderDone(ctx, ...args),
    renderDoneSending: (...args) => renderDoneSending(ctx, ...args),
    renderDraftAttachments: (...args) => renderDraftAttachments(ctx, ...args),
    renderKid: (...args) => renderKid(ctx, ...args),
    renderKontoer: (...args) => renderKontoer(ctx, ...args),
    renderProductPickers: (...args) => renderProductPickers(ctx, ...args),
    renderReadOnlyAttachmentList: (...args) => renderReadOnlyAttachmentList(ctx, ...args),
    renderReview: (...args) => renderReview(ctx, ...args),
    renderSeriesKidSummary: (...args) => renderSeriesKidSummary(ctx, ...args),
    renderSetupCard: (...args) => renderSetupCard(ctx, ...args),
    requestProposal: (...args) => requestProposal(ctx, ...args),
    resetForm: (...args) => resetForm(ctx, ...args),
    resetRecurringForm: (...args) => resetRecurringForm(ctx, ...args),
    saveDraft: (...args) => save(ctx, ...args),
    selectKonto: (...args) => selectKonto(ctx, ...args),
    selectedBankAccount: (...args) => selectedBankAccount(ctx, ...args),
    selectedFormPdfStyle: (...args) => selectedFormPdfStyle(ctx, ...args),
    sellableTaxOptions: (...args) => sellableTaxOptions(ctx, ...args),
    sendEhf: (...args) => sendEhf(ctx, ...args),
    setFormPdfStyle: (...args) => setFormPdfStyle(ctx, ...args),
    showStep: (...args) => showStep(ctx, ...args),
    syncAdvancedDefaultStyleAction: (...args) => syncAdvancedDefaultStyleAction(ctx, ...args),
    syncAutoKidForPaymentContext: (...args) => syncAutoKidForPaymentContext(ctx, ...args),
    syncDocumentDiscountUI: (...args) => syncDocumentDiscountUI(ctx, ...args),
    syncFxUI: (...args) => syncFxUI(ctx, ...args),
    syncInvoiceVatState: (...args) => syncInvoiceVatState(ctx, ...args),
    syncOpenRowState: (...args) => syncOpenRowState(ctx, ...args),
    syncPrevMonthShortcut: (...args) => syncPrevMonthShortcut(ctx, ...args),
    transmit: (...args) => transmit(ctx, ...args),
    undoPayment: (...args) => undoPayment(ctx, ...args),
    undoRefund: (...args) => undoRefund(ctx, ...args),
    unpayInvoice: (...args) => unpayInvoice(ctx, ...args),
    updateAdvancedSummary: (...args) => updateAdvancedSummary(ctx, ...args),
    updateBuyerContext: (...args) => updateBuyerContext(ctx, ...args),
    updateCopyPrevious: (...args) => updateCopyPrevious(ctx, ...args),
    updateEfakturaNote: (...args) => updateEfakturaNote(ctx, ...args),
    updateInternalNoteSummary: (...args) => updateInternalNoteSummary(ctx, ...args),
    updateNoteSummary: (...args) => updateNoteSummary(ctx, ...args),
  } satisfies FakturaActions);

  Object.assign(widgets, {
    syncSpellcheck: bindDocumentSpellcheck(dom.form),
    syncRecurringSpellcheck: bindDocumentSpellcheck(dom.recurringForm),
    ki: mountKiInputs(() => state.company.id),
    previewReview: pdfPreview(ctx, 'review'),
    previewDone: pdfPreview(ctx, 'done'),
    previewDetail: pdfPreview(ctx, 'detail'),
    ...createSettingsWidgets(ctx),
  } satisfies FakturaWidgets);

  bindLinesEvents(ctx);
  bindBankKidEvents(ctx);
  bindCustomerEvents(ctx);
  bindDraftEvents(ctx);
  bindReviewEvents(ctx);
  bindDeliveryEhfEvents(ctx);
  bindListEvents(ctx);
  bindDetailEvents(ctx);
  bindPaymentsEvents(ctx);
  bindRefundsEvents(ctx);
  bindAttachmentsEvents(ctx);
  bindRemindersWriteoffEvents(ctx);
  bindCreditRedateEvents(ctx);
  bindSettingsLogoEvents(ctx);
  bindRecurringEvents(ctx);

  ctx.dom.bankSyncBtn.addEventListener('click', () => {
    if (!ctx.state.mayWrite) return;
    const targetCompanyId = ctx.state.company.id;
    ctx.dom.bankSyncBtn.disabled = true;
    ctx.dom.bankSyncBtn.dataset.syncing = 'true';
    ctx.dom.bankSyncLabel.textContent = t('Synkroniserer bank …', 'Syncing bank …');
    setStatus(ctx.dom.bankSyncStatus, '');
    void syncAllOpenBankingAccounts(targetCompanyId, {})
      .then(async (res) => {
        if (ctx.state.company.id !== targetCompanyId) return;
        setStatus(
          ctx.dom.bankSyncStatus,
          formatSyncAllSummary(res),
          res.accounts_failed > 0 && res.accounts_synced === 0 ? 'error' : 'ok',
        );
        try {
          await ctx.actions.refresh();
        } catch {
          // Synkroniseringen lyktes; behold meldingen selv om fakturalisten ikke ble hentet på nytt.
        }
      })
      .catch((error: unknown) => {
        if (ctx.state.company.id !== targetCompanyId) return;
        setStatus(
          ctx.dom.bankSyncStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke synkronisert bankkontoene akkurat nå.',
                'Could not sync bank accounts right now.',
              ),
        );
      })
      .finally(() => {
        ctx.dom.bankSyncBtn.disabled = false;
        delete ctx.dom.bankSyncBtn.dataset.syncing;
        ctx.dom.bankSyncLabel.textContent = t('Synkroniser bank', 'Sync bank');
      });
  });

  // --- Boot ---------------------------------------------------------------------------

  const callbackErrorMarker = new URLSearchParams(window.location.search).get('error');

  if (callbackErrorMarker !== null) {
    clearPendingEhfSetup();
    setStatus(
      ctx.dom.pageStatus,
      callbackErrorMessage(callbackErrorMarker) ??
        t('Innloggingen feilet. Prøv en gang til.', 'Sign-in failed. Please try again.'),
    );
    const cleanUrl = new URL(window.location.href);
    cleanUrl.searchParams.delete('error');
    window.history.replaceState(null, '', `${cleanUrl.pathname}${cleanUrl.search}${cleanUrl.hash}`);
  }

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const current = currentCompany(companies);
      if (current === undefined) return;
      ctx.state.company = current;
      const savedListState = loadSavedFakturaListState(ctx.state.company.id);
      ctx.state.listFilter = savedListState.filter;
      ctx.state.listSort = savedListState.sort;
      // Switching reloads rather than re-deriving: a draft on screen belongs to
      // the company it was started under, and so do the customers, the next
      // invoice number and the § 5-1 checks. Carrying any of that across would
      // be a document issued in the wrong company's name, correctable only by
      // kreditnota.
      el('#company-name').textContent = ctx.state.company.name;

      // Spurt om selskapet, ikke om kontoen som eier det. Tilgang er en rad per
      // person per selskap, så en kollega invitert til bare dette selskapet har
      // ingen rolle i kontoen, og fikk «Du har lesetilgang» som «Eier»
      // (2026-10-23).
      ctx.state.mayWrite = canInCompany(ctx.state.company, 'invoices:write');
      ctx.state.mayReadBooks = canInCompany(ctx.state.company, 'ledger:read');
      ctx.state.mayWriteBooks = canInCompany(ctx.state.company, 'ledger:write');
      ctx.state.mayRegister = canInCompany(ctx.state.company, 'organization:manage');
      show(el('#readonly'), !ctx.state.mayWrite);

      const [catalogue, allParties, peppol, activeProducts, activeProjects] = await Promise.all([
        getFakturaCatalogue(),
        listParties(ctx.state.company.id),
        getPeppol(ctx.state.company.id).catch(() => null),
        listProducts(ctx.state.company.id, { activeOnly: true }).catch(() => []),
        ctx.state.mayReadBooks
          ? listTimeProjects(ctx.state.company.id, { activeOnly: true }).catch(() => [])
          : Promise.resolve([]),
      ]);
      ctx.state.catalogue = catalogue;
      ctx.state.parties = allParties.filter((p) => p.party_type === 'kunde');
      for (const party of ctx.state.parties) ctx.actions.addPartyOption(party);
      ctx.state.peppol = peppol;
      ctx.state.activeProducts = activeProducts;
      ctx.state.activeProjects = activeProjects;
      const projectWrap = document.getElementById('invoice-project-wrap');
      const projectSelect = document.getElementById('invoice-project') as HTMLSelectElement | null;
      if (projectWrap !== null && projectSelect !== null) {
        projectSelect.replaceChildren();
        const emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = t('Ingen prosjekt', 'No project');
        projectSelect.append(emptyOpt);
        const sortedProjects = activeProjects
          .slice()
          .sort((a, b) => a.code.localeCompare(b.code, 'nb') || a.name.localeCompare(b.name, 'nb'));
        for (const proj of sortedProjects) {
          const opt = document.createElement('option');
          opt.value = String(proj.id);
          opt.textContent = `${proj.code} – ${proj.name}`;
          projectSelect.append(opt);
        }
        show(projectWrap, sortedProjects.length > 0);
        projectSelect.addEventListener('change', () => ctx.actions.updateAdvancedSummary());
      }
      el<HTMLTextAreaElement>('#fill-text').maxLength = ctx.state.catalogue.ai_max_chars;
      const recurringFillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
      if (recurringFillText) recurringFillText.maxLength = ctx.state.catalogue.ai_max_chars;

      // Fullfør bekreftelse og e-fakturaoppsett hvis brukeren nettopp kom
      // tilbake fra ID-porten.
      const pendingEhf =
        callbackErrorMarker === null && ctx.state.mayRegister
          ? takePendingEhfSetup('/faktura/', ctx.state.company.id)
          : null;
      if (pendingEhf !== null && ctx.state.peppol !== null && ctx.state.peppol.available && !ctx.state.peppol.can_send) {
        try {
          const result = await completeConfirmAndActivateEhf(ctx.state.company, pendingEhf.mode, {
            fallbackToSendOnly: true,
            onCompanyConfirmed: (saved) => {
              ctx.state.company = saved;
              setActiveCompany(saved);
            },
          });
          if (result.status === 'done' && result.activation !== undefined) {
            ctx.state.peppol = result.activation.standing;
            setStatus(
              ctx.dom.pageStatus,
              localizedSetupOutcomeSentence({
                canReceive: result.activation.standing.can_receive,
                receivingConflictFallback: result.activation.receivingConflictFallback,
                confirmedNow: !current.verified,
              }),
              'ok',
            );
          } else if (result.status === 'cancelled') {
            setStatus(
              ctx.dom.pageStatus,
              t(
                'Eierskapet ble ikke bekreftet. Du kan prøve igjen når du vil aktivere e-faktura.',
                'Ownership was not confirmed. You can try again whenever you want to activate e-invoicing.',
              ),
            );
          }
        } catch (ehfError: unknown) {
          if (ctx.state.company.verified && ctx.state.peppol !== null) {
            ctx.state.peppol = { ...ctx.state.peppol, company_confirmed: true };
          }
          setStatus(
            ctx.dom.pageStatus,
            ehfError instanceof ApiError
              ? ehfError.message
              : t(
                  'Vi fikk ikke fullført oppsettet for e-faktura. Prøv igjen.',
                  'Could not complete the e-invoicing setup. Please try again.',
                ),
          );
        }
      }

      ctx.actions.updateEfakturaNote();
      ctx.actions.renderSetupCard();

      if (needsSetupGate(ctx.state.peppol) && ctx.state.mayRegister) {
        void checkCompanyExternalReceiving(ctx.state.company.id, ctx.state.company.orgnr).then((detected) => {
          ctx.state.externalReceiving = detected;
          ctx.actions.renderSetupCard();
        });
      }

      // Both notices are only worth showing to someone who can act on them, and
      // both name the place they are acted on. The VAT one is no longer only a
      // warning: the line editor selects «Ikke mva-registrert» and offers
      // nothing else, so this says what has already happened.
      if (ctx.state.company.orgnr === null) {
        el('#vat-note').textContent = t(
          'Privatperson uten organisasjonsnummer kan ikke kreve inn merverdiavgift. Alle fakturalinjer settes til 0 % mva.',
          'Private individuals without an organisation number cannot charge VAT. All invoice lines are set to 0% VAT.',
        );
      }
      show(el('#vat-note'), ctx.state.mayWrite && !ctx.actions.invoiceVatActive());
      ctx.dom.form
        .querySelector<HTMLInputElement>('[name="issue_date"]')
        ?.addEventListener('change', () => {
          const chosen = blank(ctx.dom, 'issue_date');
          const due = ctx.dom.form.querySelector<HTMLInputElement>('[name="due_date"]');
          if (chosen !== null && due !== null && ctx.state.untouched.due_date === due.value) {
            due.value = addIsoDays(chosen, ctx.state.catalogue.default_payment_term_days);
            ctx.state.untouched.due_date = due.value;
          }
          ctx.actions.syncInvoiceVatState();
          void ctx.actions.refreshKidPreview();
        });
      ctx.actions.syncPrevMonthShortcut(el<HTMLButtonElement>('#issue-date-prev-month'), (iso) => {
        setField(ctx.dom, 'issue_date', iso);
        const delivery = ctx.dom.form.querySelector<HTMLInputElement>('[name="delivery_date"]');
        if (delivery !== null && ctx.state.untouched.delivery_date === delivery.value) {
          delivery.value = iso;
          ctx.state.untouched.delivery_date = iso;
        }
        const due = ctx.dom.form.querySelector<HTMLInputElement>('[name="due_date"]');
        if (due !== null && ctx.state.untouched.due_date === due.value) {
          due.value = addIsoDays(iso, ctx.state.catalogue.default_payment_term_days);
          ctx.state.untouched.due_date = due.value;
        }
        ctx.actions.syncInvoiceVatState();
        void ctx.actions.refreshKidPreview();
      });
      ctx.dom.form
        .querySelector<HTMLInputElement>('[name="delivery_date"]')
        ?.addEventListener('change', () => ctx.actions.syncInvoiceVatState());
      if (ctx.state.company.orgnr === null) {
        const kontoMissingEl = el('#konto-missing');
        const kontoLink = kontoMissingEl.querySelector('a');
        kontoMissingEl.replaceChildren(
          document.createTextNode(
            t(
              'Du har ikke lagt inn noe kontonummer ennå, så ingen faktura kan utstedes. Den ville sagt hva kunden skylder, men ikke hvor det skal betales. ',
              'You have not added a bank account number yet, so no invoice can be issued. It would state what the customer owes, but not where to pay. ',
            ),
          ),
          ...(kontoLink ? [kontoLink, document.createTextNode('.')] : []),
        );
      }
      show(
        el('#konto-missing'),
        ctx.state.mayWrite && invoiceEligibleBankAccounts(ctx.state.company.bank_accounts).length === 0,
      );
      ctx.actions.renderKontoer();
      ctx.actions.renderSeriesKidSummary();
      paintSettingsSummaryLogoAndStyle(ctx);
      // The model is offered only where it can be used at all: a deployment
      // without a key has opted out, a company that turned KI off on /ki has
      // opted out for this set of books, and a viewer has nothing to draft.
      ctx.state.kiOffered =
        ctx.state.mayWriteBooks && ctx.state.catalogue.ai_available && ctx.state.company.ki_enabled;
      show(el('#fill-card'), ctx.state.kiOffered);
      const recurringFillCard = document.querySelector<HTMLDetailsElement>('#recurring-fill-card');
      if (recurringFillCard) show(recurringFillCard, ctx.state.kiOffered);
      // Hvilke nivåer selskapet har nå. Ikke ventet på: boksene virker på
      // «Lite» til svaret kommer, og nivåvalget vises når det er kommet.
      if (ctx.state.kiOffered) void ctx.widgets.ki.refresh();

      ctx.actions.renderProductPickers();
      ctx.actions.populateRecurringParties();
      syncRecurringSettingsUI(ctx);
      syncRecurringGateUI(ctx);
      ctx.widgets.settingsPdfStylePicker.sync({
        companyId: ctx.state.company.id,
        style: ctx.state.company.invoice_pdf_style,
        writable: ctx.state.mayWriteBooks,
      });
      ctx.widgets.settingsEmailStylePicker.sync({
        companyId: ctx.state.company.id,
        style: ctx.state.company.invoice_email_style ?? ctx.state.company.invoice_pdf_style,
        logoLayout: ctx.state.company.email_logo_layout ?? ctx.state.company.logo_layout,
        writable: ctx.state.mayWriteBooks,
      });
      ctx.widgets.advancedStylePreview.syncVisibility(true);
      if (ctx.state.mayWriteBooks) {
        const targetCompanyId = ctx.state.company.id;
        void getOpenBankingOverview(targetCompanyId)
          .then((overview) => {
            if (ctx.state.company.id !== targetCompanyId) return;
            show(ctx.dom.bankSyncWrap, hasSyncablePsd2Account(overview));
          })
          .catch(() => {
            // Bankintegrasjon er valgfri; fakturasiden skal fungere normalt uten PSD2.
            show(ctx.dom.bankSyncWrap, false);
          });
      } else {
        show(ctx.dom.bankSyncWrap, false);
      }
      const handoff = consumeKiHandoff('faktura_fyll', ctx.state.company.id);
      const draftPrefillHandoff =
        handoff === null ? consumeKiHandoff('faktura_draft_prefill', ctx.state.company.id) : null;
      const recurringHandoff =
        handoff === null && draftPrefillHandoff === null
          ? consumeKiHandoff('fast_faktura_fyll', ctx.state.company.id)
          : null;
      const wantsHandoff = handoff !== null && ctx.state.mayWrite;
      const wantsDraftPrefillHandoff = draftPrefillHandoff !== null && ctx.state.mayWrite;
      const wantsRecurringHandoff = recurringHandoff !== null && ctx.state.mayWrite;
      show(el('#tab-ny'), ctx.state.mayWrite);
      show(el('#list-empty-actions'), ctx.state.mayWrite);
      if (ctx.state.mayWrite) {
        ctx.actions.resetForm();
        ctx.actions.resetRecurringForm();
        void ctx.actions.refreshKidPreview().catch(() => {});
      } else {
        ctx.actions.showStep('form');
      }
      // «Ny faktura» er første fane og åpen som standard for brukere med
      // skrivetilgang; lesere lander direkte på «Fakturaer». Sett riktig fane
      // før innholdet vises for å unngå blink på dype lenker (#faste, #innstillinger-faste).
      const initialHash = window.location.hash;
      const initialTab =
        wantsHandoff || wantsDraftPrefillHandoff
          ? 'ny'
          : wantsRecurringHandoff || initialHash === '#faste'
            ? 'faste'
            : initialHash === '#fakturaer'
              ? 'fakturaer'
              : initialHash === '#logo' ||
                  initialHash === '#innstillinger' ||
                  initialHash === '#innstillinger-vanlige' ||
                  initialHash === '#innstillinger-faste' ||
                  initialHash === '#oppsett-faste' ||
                  initialHash === '#firmalogo' ||
                  initialHash === '#nummerserie' ||
                  initialHash === '#kid' ||
                  initialHash === '#utseende' ||
                  initialHash === '#epost-utseende'
                ? 'logo'
                : initialHash === '#ny'
                  ? 'ny'
                  : ctx.state.mayWrite
                    ? 'ny'
                    : 'fakturaer';
      ctx.actions.activateTab(initialTab);

      // Hent fakturalisten, faste fakturaer, logo og nummerserie i bakgrunnen uten å
      // blokkere «Ny faktura», «Faste fakturaer» eller «Innstillinger» bak «Henter fakturaer …».
      // Start refresh() før #content vises slik at «Henter fakturaer …» står klar
      // inne i Fakturaer-fanen fra første bilde.
      void ctx.actions.refresh().catch((listError: unknown) => {
        setStatus(
          ctx.dom.pageStatus,
          listError instanceof ApiError
            ? listError.message
            : t('Vi fikk ikke hentet fakturaene.', 'Could not load the invoices.'),
        );
      });
      void ctx.actions.refreshRecurring().catch(() => {});
      void ctx.actions.refreshLogo().catch(() => {});
      void ctx.actions.refreshNumberSeries().catch(() => {});
      void ctx.actions.refreshPending();

      el('#loading').hidden = true;
      el('#content').hidden = false;

      async function applyHashTarget(): Promise<void> {
        const hash = window.location.hash;
        if (
          hash === '#logo' ||
          hash === '#innstillinger' ||
          hash === '#innstillinger-vanlige' ||
          hash === '#innstillinger-faste' ||
          hash === '#oppsett-faste' ||
          hash === '#firmalogo' ||
          hash === '#nummerserie' ||
          hash === '#kid' ||
          hash === '#utseende' ||
          hash === '#epost-utseende'
        ) {
          ctx.actions.activateTab('logo');
          if (hash === '#nummerserie') {
            openSettingsAccordion('nummerserie');
          } else if (hash === '#kid') {
            openSettingsAccordion('kid');
          } else if (hash === '#firmalogo') {
            openSettingsAccordion('firmalogo');
          } else if (hash === '#utseende') {
            openSettingsAccordion('utseende');
          } else if (hash === '#epost-utseende') {
            openSettingsAccordion('epost-utseende');
          } else if (hash === '#innstillinger-faste' || hash === '#oppsett-faste') {
            openSettingsAccordion('oppsett-faste');
          }
          return;
        }
        if (hash === '#faste') {
          ctx.actions.activateTab('faste');
          return;
        }
        if (hash === '#fakturaer') {
          ctx.actions.activateTab('fakturaer');
          return;
        }
        if (hash === '#ny') {
          ctx.actions.activateTab('ny');
          return;
        }
        const draftId = parseActionHashId(hash, 'utkast');
        const fakturaId = parseActionHashId(hash, 'faktura');
        const targetId = draftId ?? fakturaId;
        if (targetId === null) return;
        const found =
          ctx.state.documents.find((item) => item.id === targetId) ??
          (await getFaktura(ctx.state.company.id, targetId).catch(() => null));
        if (found !== null) {
          if (ctx.state.mayWrite && found.status === 'utkast') {
            ctx.actions.loadIntoForm(found);
            return;
          }
          ctx.actions.openDetail(found);
          return;
        }
        ctx.actions.activateTab('fakturaer');
        for (const prev of ctx.dom.listBody.querySelectorAll<HTMLTableRowElement>(
          'tr[data-focused="true"]',
        )) {
          delete prev.dataset.focused;
        }
        const row = document.getElementById(`utkast-${targetId}`);
        if (row instanceof HTMLTableRowElement) {
          row.dataset.focused = 'true';
          row.scrollIntoView({ behavior: 'auto', block: 'center' });
        }
      }

      if (wantsHandoff && handoff !== null) {
        ctx.actions.activateTab('ny');
        ctx.dom.fillCard.open = true;
        const fillText = el<HTMLTextAreaElement>('#fill-text');
        const limit = fillText.maxLength > 0 ? fillText.maxLength : 2000;
        fillText.value = handoff.text.slice(0, limit);
        el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (ctx.state.kiOffered) void ctx.actions.requestProposal(handoff.level);
      } else if (wantsDraftPrefillHandoff && draftPrefillHandoff !== null) {
        ctx.actions.activateTab('ny');
        ctx.dom.fillCard.open = true;
        if (draftPrefillHandoff.prompt) {
          const fillText = el<HTMLTextAreaElement>('#fill-text');
          const limit = fillText.maxLength > 0 ? fillText.maxLength : 2000;
          fillText.value = draftPrefillHandoff.prompt.slice(0, limit);
        }
        el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (getDraftClarifications(draftPrefillHandoff.draft).length > 0) {
          showPendingBuyerSuggestion(ctx, draftPrefillHandoff.draft);
        } else {
          completeProposalFill(ctx, draftPrefillHandoff.draft);
        }
      } else if (wantsRecurringHandoff && recurringHandoff !== null) {
        ctx.actions.activateTab('faste');
        if (!isRecurringSetupReady(ctx.state.company)) {
          ctx.state.pendingRecurringHandoff = recurringHandoff;
          syncRecurringGateUI(ctx);
        } else if (recurringHandoff.fast_faktura !== null) {
          applyRecurringAiDraft(ctx, recurringHandoff.fast_faktura, {
            promptText: recurringHandoff.prompt,
          });
        } else if (recurringHandoff.prompt) {
          show(el('#recurring-form-card'), ctx.state.mayWrite);
          const recurringFillCard = document.querySelector<HTMLDetailsElement>(
            '#recurring-fill-card',
          );
          if (recurringFillCard) {
            show(recurringFillCard, ctx.state.kiOffered);
            recurringFillCard.open = true;
          }
          const fillText = document.querySelector<HTMLTextAreaElement>('#recurring-fill-text');
          if (fillText) {
            const limit = fillText.maxLength > 0 ? fillText.maxLength : 2000;
            fillText.value = recurringHandoff.prompt.slice(0, limit);
          }
          el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
          if (ctx.state.kiOffered) void requestRecurringAiProposal(ctx, recurringHandoff.level);
        }
      } else if (window.location.hash !== '') {
        await applyHashTarget();
      }
      window.addEventListener('hashchange', () => {
        void applyHashTarget();
      });
    } catch (error: unknown) {
      el('#loading').hidden = true;
      setStatus(
        ctx.dom.pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet fakturaene.', 'Could not load the invoices.'),
      );
    }
  });
}
