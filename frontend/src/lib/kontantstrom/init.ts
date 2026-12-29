import {
  ApiError,
  getCompanyCatalogue,
  getInboundEmailSettings,
  listDimensions,
  listParties,
  type Dimension,
} from '../api';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { fileSize, isoDate, todayIso } from '../format';
import { t } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import { canInCompany, loadSession, redirectToLogin } from '../session';
import { fillTaxSelect, narrowTaxSelect } from '../taxcodes';
import { createAiReading } from './ai_reading';
import { createBulkImport } from './bulk_import';
import { createCompactBookingCard } from './compact_card';
import { createFileDuplicates } from './duplicates';
import { createFormSubmit } from './form_submit';
import { createPartyCombobox } from './parties';
import { createPrefill } from './prefill';
import { createRegister } from './register';
import { createSplitLines } from './split_lines';
import { activeDimensions, createKontantstromContext } from './state';
import { createSuggestions } from './suggestions';
import { createTypePrompts } from './type_prompts';

export function initKontantstromPage(): void {
  const ctx = createKontantstromContext();

  const splitLines = createSplitLines(ctx);
  const typePrompts = createTypePrompts(ctx);
  const partyCombobox = createPartyCombobox(ctx);
  const duplicates = createFileDuplicates(ctx);
  const suggestions = createSuggestions(ctx);
  const aiReading = createAiReading(ctx);
  const register = createRegister(ctx);
  const formSubmit = createFormSubmit(ctx);
  const prefill = createPrefill(ctx);
  const bulkImport = createBulkImport(ctx);
  const compactCard = createCompactBookingCard(ctx);

  Object.assign(ctx.actions, {
    syncPaymentMethodGuard: splitLines.syncPaymentMethodGuard,
    syncReverseChargeHint: splitLines.syncReverseChargeHint,
    syncPartialVatVisibility: splitLines.syncPartialVatVisibility,
    syncRentVatPrompt: typePrompts.syncRentVatPrompt,
    syncAsWithdrawalHint: typePrompts.syncAsWithdrawalHint,
    fillTypes: splitLines.fillTypes,
    dimensionSelects: splitLines.dimensionSelects,
    chosenDimensions: splitLines.chosenDimensions,
    openSplit: splitLines.openSplit,
    closeSplit: splitLines.closeSplit,
    readCompositeLineValues: splitLines.readCompositeLineValues,
    compositeLines: splitLines.compositeLines,
    applyType: splitLines.applyType,
    fillAccounts: splitLines.fillAccounts,
    movement: splitLines.movement,
    preferredPartyType: splitLines.preferredPartyType,

    partyChoice: partyCombobox.partyChoice,
    setPartyText: partyCombobox.setPartyText,
    fillParties: partyCombobox.fillParties,
    showPartyNote: partyCombobox.showPartyNote,
    chosenParty: partyCombobox.chosenParty,

    mergeDuplicateMatches: duplicates.mergeDuplicateMatches,
    refreshDuplicateWarning: duplicates.refreshDuplicateWarning,
    showFiles: duplicates.showFiles,
    clearFile: duplicates.clearFile,

    markField: suggestions.markField,
    clearMarks: suggestions.clearMarks,
    openMissingBilagDialog: suggestions.openMissingBilagDialog,
    applySuggestion: suggestions.applySuggestion,
    revealFields: suggestions.revealFields,
    syncAiFillButton: suggestions.syncAiFillButton,
    applyDescriptionPlaceholder: suggestions.applyDescriptionPlaceholder,
    describing: suggestions.describing,
    markUnread: suggestions.markUnread,
    markRead: suggestions.markRead,
    hideDirectionConfirm: suggestions.hideDirectionConfirm,
    showDirectionConfirm: suggestions.showDirectionConfirm,

    offerQuestions: aiReading.offerQuestions,
    dropQuestions: aiReading.dropQuestions,
    cancelReading: aiReading.cancelReading,
    advance: aiReading.advance,
    confirmDirection: aiReading.confirmDirection,
    readDocuments: aiReading.readDocuments,

    populateFilterYears: register.populateFilterYears,
    populateFilterParties: register.populateFilterParties,
    isRegisterFiltered: register.isRegisterFiltered,
    loadRegisterPage: register.loadRegisterPage,
    focusRegisterEntry: register.focusRegisterEntry,
    focusHashEntry: register.focusHashEntry,

    renderSummary: prefill.renderSummary,
    showPostedReceipt: formSubmit.showPostedReceipt,
    hidePostedReceipt: formSubmit.hidePostedReceipt,
    beginEdit: formSubmit.beginEdit,
    endEdit: formSubmit.endEdit,
    syncFormLabels: formSubmit.syncFormLabels,
    fillFromMva: prefill.fillFromMva,
    refresh: formSubmit.refresh,
    submitForm: formSubmit.submitForm,

    setBulkPanelOpen: bulkImport.setBulkPanelOpen,

    syncCompactCard: compactCard.syncAfterSuggestion,
    refreshCompactCard: compactCard.refresh,
    openCompactEditor: compactCard.openFullEditor,
    hideCompactCard: compactCard.hide,
    setCompactBusy: compactCard.setBusy,
  });

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();

      if (companies.length === 0) {
        // Nothing to book into yet; the overview is where a company is created.
        window.location.href = '/';
        return;
      }

      const current = currentCompany(companies);
      if (current === undefined) return;
      ctx.company = current;
      el('#company-name').textContent = ctx.company.name;
      if (!canInCompany(ctx.company, 'ledger:read')) {
        ctx.loading.hidden = true;
        setStatus(
          ctx.pageStatus,
          t(
            'Du har ikke tilgang til å lese regnskapet.',
            'You do not have permission to view the ledger.',
          ),
        );
        return;
      }
      // Selskapets egen katalog, ikke den felles: standardkoden følger
      // mva-registreringen, og en type med deaktivert konto tilbys ikke.
      ctx.catalogue = await getCompanyCatalogue(ctx.company.id);
      // Spurt om selskapet, ikke om kontoen som eier det. Tilgang er en rad per
      // person per selskap, så en kollega invitert til bare dette selskapet har
      // ingen rolle i kontoen, og fikk «Du har lesetilgang» som «Eier»
      // (2026-10-23).
      ctx.mayWrite = canInCompany(ctx.company, 'ledger:write');
      show(el('#form-card'), ctx.mayWrite);
      bulkImport.setBulkToggleVisible(ctx.mayWrite);
      show(el('#readonly'), !ctx.mayWrite);
      // Hvilke KI-nivåer selskapet har nå. Ikke ventet på: lesingen virker på
      // «Lite» til svaret kommer.
      if (ctx.mayWrite) {
        if (isKiAvailable()) void ctx.ki.refresh();
        else ctx.actions.revealFields();
      }

      fillTaxSelect(ctx.taxSelect, ctx.catalogue.tax_codes);

      const dateInput = el<HTMLInputElement>('#date-input');
      const vatDateHint = el<HTMLSpanElement>('#vat-date-hint');
      let vatCatalogueRequest = 0;

      const refreshVatForDate = async (rawDate: string): Promise<void> => {
        const effectiveDate = rawDate || todayIso();
        const active = isVatActiveOn(ctx.company, effectiveDate);
        if (
          ctx.company.vat_registered_from !== null ||
          ctx.company.vat_registered_until !== null
        ) {
          if (
            !active &&
            (ctx.company.vat_registered || ctx.company.vat_registered_until !== null)
          ) {
            vatDateHint.textContent =
              'Selskapet var ikke mva-registrert på denne datoen, så hele beløpet føres uten mva (kode 0).';
            vatDateHint.hidden = false;
          } else if (
            active &&
            !ctx.company.vat_registered &&
            ctx.company.vat_registered_until !== null
          ) {
            vatDateHint.textContent = `Selskapet var mva-registrert på denne datoen (til og med ${isoDate(ctx.company.vat_registered_until)}), så mva-koder er tilgjengelige.`;
            vatDateHint.hidden = false;
          } else {
            vatDateHint.textContent = '';
            vatDateHint.hidden = true;
          }
        } else {
          vatDateHint.textContent = '';
          vatDateHint.hidden = true;
        }
        if (active === ctx.catalogue.vat_registered) return;
        const reqId = ++vatCatalogueRequest;
        try {
          const next = await getCompanyCatalogue(ctx.company.id, effectiveDate);
          if (reqId !== vatCatalogueRequest) return;
          ctx.catalogue = next;
          const prevType = ctx.typeSelect.value;
          const prevTax = ctx.taxSelect.value;
          fillTaxSelect(ctx.taxSelect, ctx.catalogue.tax_codes);
          if (prevType !== '') {
            const chosen = ctx.catalogue.types.find((entry) => entry.code === prevType);
            if (chosen !== undefined) {
              const allowed = new Set(ctx.catalogue.tax_codes.map((c) => c.code));
              const editingTax = ctx.editing?.tax_code ?? '';
              const preferredTax = prevTax !== '' ? prevTax : editingTax;
              ctx.taxSelect.value =
                preferredTax !== '' &&
                allowed.has(preferredTax) &&
                (ctx.touched.has('tax_code') || ctx.editing !== null)
                  ? preferredTax
                  : chosen.default_tax_code;
              narrowTaxSelect(ctx.taxSelect, chosen.books_as);
            } else {
              splitLines.fillTypes();
            }
          }
          splitLines.syncPartialVatVisibility();
          typePrompts.syncRentVatPrompt();
          compactCard.refresh();
          for (const lineTax of ctx.lineList.querySelectorAll<HTMLSelectElement>('.line-tax')) {
            const prevLineTax = lineTax.value;
            const row = lineTax.closest<HTMLElement>('.line-item');
            const lineTypeCode =
              row?.querySelector<HTMLSelectElement>('.line-type-select')?.value ?? '';
            const chosen = ctx.catalogue.types.find((entry) => entry.code === lineTypeCode);
            fillTaxSelect(lineTax, ctx.catalogue.tax_codes);
            const allowed = new Set(ctx.catalogue.tax_codes.map((c) => c.code));
            if (prevLineTax !== '' && allowed.has(prevLineTax)) {
              lineTax.value = prevLineTax;
            } else if (chosen !== undefined) {
              lineTax.value = chosen.default_tax_code;
            }
            narrowTaxSelect(lineTax, chosen?.books_as ?? null);
            lineTax.dispatchEvent(new Event('change'));
          }
        } catch {
          // Behold forrige katalog hvis dato-oppslaget feiler; backend kontrollerer uansett.
        }
      };

      dateInput.addEventListener('change', () => {
        void refreshVatForDate(dateInput.value);
      });

      dateInput.value = todayIso();
      void refreshVatForDate(dateInput.value);
      el('#file-hint').textContent =
        `Dra PDF-en hit, eller velg fil. Maks ${fileSize(ctx.catalogue.max_attachment_bytes)}.`;
      splitLines.fillTypes();

      // Asked together, not one after the other. The counterparty list and the
      // register are two independent questions about the same company, and in
      // single file the second could not leave the browser until the first had
      // crossed the country and come back. Nothing between them reads
      // `parties`, so there was nothing ordering them but the way it was
      // written.
      // Dimensjonene i samme slengen. En liste som ikke kom, stopper ikke
      // registeret: skjemaet tilbyr da ingen, og føringen går fint uten.
      register.populateFilterYears();
      const [loadedParties, loadedDimensions, inboxSettings] = await Promise.all([
        listParties(ctx.company.id),
        listDimensions(ctx.company.id).catch((): Dimension[] => []),
        getInboundEmailSettings(ctx.company.id).catch(() => null),
        formSubmit.refresh(),
      ]);
      ctx.parties = loadedParties;
      partyCombobox.fillParties();
      register.populateFilterParties();
      ctx.dimensionList = loadedDimensions;
      splitLines.dimensionSelects(ctx.dimensionFields, []);
      show(ctx.dimensionFields, !ctx.splitting && activeDimensions(ctx).length > 0);

      if (inboxSettings !== null && inboxSettings.enabled) {
        const tipAddr = el('#inbox-tip-addr');
        const tipCopy = el<HTMLButtonElement>('#inbox-tip-copy');
        tipAddr.textContent = inboxSettings.address;
        tipCopy.addEventListener('click', () => {
          const clip = navigator.clipboard;
          if (clip === undefined || typeof clip.writeText !== 'function') return;
          void clip
            .writeText(inboxSettings.address)
            .then(() => {
              tipCopy.textContent = 'Kopiert!';
              window.setTimeout(() => {
                tipCopy.textContent = 'Kopier';
              }, 1800);
            })
            .catch(() => undefined);
        });
        show(el('#inbox-tip'), true);
      }

      ctx.loading.hidden = true;
      ctx.content.hidden = false;
      register.focusHashEntry();
      window.addEventListener('hashchange', register.focusHashEntry);

      await prefill.applyUrlAndHandoffPrefills(dateInput, refreshVatForDate);
    } catch (error: unknown) {
      ctx.loading.hidden = true;
      setStatus(
        ctx.pageStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke hentet registeret.',
      );
    }
  });
}
