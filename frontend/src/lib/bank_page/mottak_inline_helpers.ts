import {
  interpretDocumentStreaming,
  type BankLine,
  type CompanyCatalogue,
} from '../api';
import { setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import { mountInlineThinking } from '../kithinking';
import { isVatActiveOn } from '../oppgjor';
import {
  NON_DEDUCTIBLE_REVERSE_CHARGE_CODES,
  fillTaxSelect,
  narrowTaxSelect,
  reverseChargeHint,
} from '../taxcodes';
import {
  applyKiProposalToLineControls,
  findEntryType,
  getCatalogueForDate,
  message,
  node,
  type BankPageContext,
} from './state';
import { isSubledgerSettlementType } from './subledger_settlement';

export interface MottakTaxFieldControls {
  taxField: HTMLLabelElement;
  taxSelect: HTMLSelectElement;
  taxReverseHint: HTMLSpanElement;
  refreshTax: (keepSelected: boolean) => void;
  syncRevHint: () => void;
  ensureDateCatalogue: () => void;
}

/** Build the VAT code field for inline EHF / Mottatt cards with historical VAT-date support. */
export function createMottakTaxField(
  ctx: BankPageContext,
  line: BankLine,
  typeSelect: HTMLSelectElement,
  suggestedTaxCode: string | null | undefined,
  resetUserPickOnTypeChange: boolean,
): MottakTaxFieldControls {
  const vatActive = isVatActiveOn(ctx.company, line.booking_date);
  let activeCatalogue: CompanyCatalogue | null = ctx.catalogue;
  let dateCatalogueLoaded = false;
  const taxField = node('label', undefined, 'field');
  const taxSelect = node('select');
  const taxReverseHint = node('span', '', 'field-hint tax-reverse-hint');
  taxReverseHint.hidden = true;

  const syncRevHint = (): void => {
    const hint = reverseChargeHint(taxSelect.value);
    taxReverseHint.textContent = hint ?? '';
    show(taxReverseHint, hint !== null);
  };

  const refreshTax = (keepSelected: boolean, applySuggested = false): void => {
    const cat = activeCatalogue ?? ctx.catalogue;
    const rawCodes = cat?.tax_codes ?? [];
    const codes =
      !vatActive && (cat?.vat_registered ?? false)
        ? rawCodes.filter(
            (code) =>
              code.code === '0' ||
              (ctx.company.orgnr !== null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code.code)),
          )
        : rawCodes;
    const prev = taxSelect.value;
    fillTaxSelect(taxSelect, codes.length > 0 ? codes : rawCodes);
    const entry =
      cat?.types.find((item) => item.code === typeSelect.value) ??
      findEntryType(ctx, typeSelect.value);
    const noVatOnly = isSubledgerSettlementType(typeSelect.value);
    narrowTaxSelect(taxSelect, entry?.books_as ?? line.direction, noVatOnly);
    const hasOpt = (val: string): boolean =>
      Array.from(taxSelect.options).some((opt) => !opt.hidden && opt.value === val);
    if (noVatOnly) {
      if (hasOpt('0')) taxSelect.value = '0';
    } else if (keepSelected && prev !== '' && hasOpt(prev)) {
      taxSelect.value = prev;
    } else {
      const suggested = applySuggested ? (suggestedTaxCode ?? '') : '';
      const preferred =
        suggested !== '' && hasOpt(suggested)
          ? suggested
          : vatActive
            ? (entry?.default_tax_code ?? '0')
            : '0';
      if (hasOpt(preferred)) taxSelect.value = preferred;
      else if (hasOpt(entry?.default_tax_code ?? '0')) {
        taxSelect.value = entry?.default_tax_code ?? '0';
      }
    }
    syncRevHint();
    const visibleOpts = Array.from(taxSelect.options).filter((opt) => !opt.hidden).length;
    show(taxField, vatActive || visibleOpts > 1);
  };

  const ensureDateCatalogue = (): void => {
    if (
      dateCatalogueLoaded ||
      ctx.catalogue === null ||
      vatActive === ctx.catalogue.vat_registered
    ) {
      return;
    }
    dateCatalogueLoaded = true;
    const companyId = ctx.company.id;
    void getCatalogueForDate(ctx, line.booking_date)
      .then((dateCat) => {
        if (!taxSelect.isConnected || ctx.company?.id !== companyId) return;
        activeCatalogue = dateCat;
        refreshTax(Boolean(taxSelect.dataset.userPicked), !taxSelect.dataset.userPicked);
      })
      .catch(() => {
        dateCatalogueLoaded = false;
      });
  };

  refreshTax(false, true);
  typeSelect.addEventListener('change', () => {
    if (resetUserPickOnTypeChange) {
      delete taxSelect.dataset.userPicked;
      refreshTax(false);
    } else {
      refreshTax(Boolean(taxSelect.dataset.userPicked));
    }
  });
  taxSelect.addEventListener('change', () => {
    taxSelect.dataset.userPicked = '1';
    syncRevHint();
  });
  return { taxField, taxSelect, taxReverseHint, refreshTax, syncRevHint, ensureDateCatalogue };
}

/** Attach an abort-safe «Les med KI» button to an inline EHF or Mottatt booking form. */
export function attachMottakKiReadButton(options: {
  ctx: BankPageContext;
  line: BankLine;
  form: HTMLFormElement;
  actionRow: HTMLElement;
  kiThinkSlot: HTMLElement;
  kiNote: HTMLElement;
  statusEl: HTMLElement;
  typeSelect: HTMLSelectElement;
  taxSelect: HTMLSelectElement;
  descInput: HTMLInputElement;
  partySelect: HTMLSelectElement | null;
  refreshTax: (keepSelected: boolean) => void;
  syncRevHint: () => void;
  initialLabel: string;
  fetchErrorText: string;
  readErrorText: string;
  hintText: string;
  loadFile: (companyId: number) => Promise<File | null>;
}): void {
  const {
    ctx,
    line,
    form,
    actionRow,
    kiThinkSlot,
    kiNote,
    statusEl,
    typeSelect,
    taxSelect,
    descInput,
    partySelect,
    refreshTax,
    syncRevHint,
    initialLabel,
    fetchErrorText,
    readErrorText,
    hintText,
    loadFile,
  } = options;
  if (!isKiAvailable() || !ctx.company.ki_enabled) return;

  const kiBtn = node('button', t('Les med KI', 'Read with AI'), 'btn btn-ghost btn-small');
  kiBtn.type = 'button';
  kiBtn.addEventListener('click', () => {
    if (kiBtn.disabled) return;
    const companyId = ctx.company.id;
    kiBtn.disabled = true;
    kiBtn.textContent = t('Leser …', 'Reading …');
    statusEl.hidden = true;
    show(kiNote, false);
    const thinking = mountInlineThinking(kiThinkSlot, {
      initialLabel,
      hasAttachments: true,
      mode: 'pipeline',
      signal: ctx.renderAbort.signal,
    });
    let finished = false;
    void (async () => {
      const file = await loadFile(companyId);
      if (!form.isConnected || ctx.company?.id !== companyId) return;
      if (file === null) {
        throw new Error(fetchErrorText);
      }
      const proposal = await interpretDocumentStreaming(companyId, [file], hintText, {
        retning: line.direction,
        niva: 'free',
        bekreftetRetning: true,
        onStatus: (st) => {
          if (form.isConnected) thinking.pushStatus(st);
        },
        onThinking: (piece) => {
          if (form.isConnected) thinking.appendThinking(piece);
        },
      });
      if (!form.isConnected || ctx.company?.id !== companyId) return;
      const done = thinking.finish();
      finished = true;
      if (!done.hasThinking && done.steps.length === 0) {
        kiThinkSlot.replaceChildren();
        show(kiThinkSlot, false);
      }
      applyKiProposalToLineControls(
        ctx,
        proposal,
        line,
        typeSelect,
        taxSelect,
        descInput,
        partySelect,
        refreshTax,
        syncRevHint,
      );
      kiNote.textContent =
        proposal.warnings.length > 0
          ? proposal.warnings.join(' ')
          : t(
              'Forslaget er fylt ut med KI. Kontroller kategori og mva-kode før du bokfører.',
              'Filled with AI. Check the category and VAT code before booking.',
            );
      show(kiNote, true);
    })()
      .catch((error: unknown) => {
        thinking.stop();
        if (!form.isConnected || ctx.company?.id !== companyId) return;
        kiThinkSlot.replaceChildren();
        show(kiThinkSlot, false);
        show(kiNote, false);
        setStatus(statusEl, message(error, readErrorText));
      })
      .finally(() => {
        if (!finished) thinking.stop();
        kiBtn.disabled = false;
        kiBtn.textContent = t('Les med KI', 'Read with AI');
      });
  });
  actionRow.append(kiBtn);
}
