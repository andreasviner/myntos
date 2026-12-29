/**
 * Customer selector, Enhetsregisteret lookup, buyer summary pill, combobox, and form summaries.
 */
import {
  ApiError,
  createParty,
  lookupUnit,
  searchUnits,
  type Party,
  type RegisteredUnit,
} from '../api';
import { el, show } from '../dom';
import {
  dedupeRegisterHits,
  evaluateBuyerCompleteness,
  filterSavedParties,
  formatBuyerAddressLine,
  formatBuyerOrgnr,
  summarizeAdvancedSettings,
  type BuyerSnapshot,
} from '../faktura-buyer';
import { t } from '../i18n';
import {
  blankBuyerField,
  getBuyerField,
  isManualBuyerField,
  setBuyerField,
  syncManualBuyerDom,
  type ManualBuyerField,
} from './buyer_fields';
import { blank, kidWanted, setChecked, setField, value } from './dom';
import { syncBuyerContactSuggestions, syncContactChipActiveState } from './buyer_contacts';
import { describe, digitsOf, localizedOrgnrHint } from './labels';
import type { BuyerOptionItem, FakturaContext } from './state';

export function selectedParty(ctx: FakturaContext): Party | null {
  if (ctx.dom.partySelect.value === '') return null;
  const id = Number(ctx.dom.partySelect.value);
  return ctx.state.parties.find((party) => party.id === id) ?? null;
}

export function fillFromRegister(ctx: FakturaContext, unit: RegisteredUnit): void {
  const fill = (
    name: Exclude<ManualBuyerField, 'buyer_country'>,
    nextValue: string | null,
    ours: string | null,
  ): void => {
    if (nextValue === null) return;
    const current = getBuyerField(ctx, name);
    // An empty field, or one still holding what a previous lookup put there,
    // is ours to fill. Anything else the user typed deliberately.
    if (current === '' || current === ours) {
      setBuyerField(ctx, name, nextValue);
      // The form wrote it, so the box at the top may write over it too. Without
      // this, pasting a second text after the register filled the address
      // answered «Kjøperen sto allerede i skjemaet» about an address nobody typed.
      ctx.state.untouched[name] = nextValue;
    }
  };
  fill('buyer_name', unit.name, ctx.state.registered?.name ?? null);
  fill('buyer_address_line', unit.address_line, ctx.state.registered?.address_line ?? null);
  fill('buyer_postal_code', unit.postal_code, ctx.state.registered?.postal_code ?? null);
  fill('buyer_city', unit.city, ctx.state.registered?.city ?? null);
  if (unit.country) {
    setBuyerField(ctx, 'buyer_country', unit.country);
  }
  // A unit in Enhetsregisteret is bokføringspliktig, and that is the answer
  // that decides whether the e-invoice requirement applies to this document.
  setChecked(ctx.dom, 'buyer_is_business', true);
  ctx.state.registered = unit;
}

/**
 * Look the buyer up while the organisasjonsnummer is being typed.
 *
 * The number is also what an EHF invoice is addressed by, since it becomes the
 * Peppol participant identifier, so getting it from the register rather than
 * from memory is what keeps the document deliverable from 2027.
 */
let buyerLookupTimer: ReturnType<typeof setTimeout> | undefined;
let buyerLookupTicket = 0;

/** Cancel any pending or in-flight Enhetsregisteret lookup for buyer_orgnr. */
export function cancelBuyerOrgnrLookup(): void {
  clearTimeout(buyerLookupTimer);
  buyerLookupTimer = undefined;
  buyerLookupTicket += 1;
}

/**
 * Look up a 9-digit organisasjonsnummer in Enhetsregisteret and fill blank buyer fields.
 *
 * Exposed as a direct helper so KI prefill can trigger the same lookup without
 * dispatching a synthetic DOM `input` event on `buyer_orgnr` (which would tell
 * Chrome Autofill that the user manually edited the address form).
 */
export function lookupBuyerOrgnr(ctx: FakturaContext, rawOrgnr: string, delayMs = 0): void {
  clearTimeout(buyerLookupTimer);
  ctx.actions.updateCopyPrevious();
  const orgnr = digitsOf(rawOrgnr);
  if (orgnr.length !== 9) {
    buyerLookupTicket += 1;
    ctx.dom.orgnrHint.textContent = localizedOrgnrHint();
    return;
  }
  const run = (): void => {
    const ticket = ++buyerLookupTicket;
    ctx.dom.orgnrHint.textContent = t(
      'Slår opp i Enhetsregisteret …',
      'Looking up in Enhetsregisteret …',
    );
    void lookupUnit(orgnr)
      .then((unit) => {
        if (ticket !== buyerLookupTicket) return;
        fillFromRegister(ctx, unit);
        ctx.dom.orgnrHint.textContent = describe(unit);
        updateBuyerContext(ctx);
      })
      .catch((error: unknown) => {
        if (ticket !== buyerLookupTicket) return;
        ctx.state.registered = null;
        ctx.dom.orgnrHint.textContent =
          error instanceof ApiError
            ? `${error.message} ${t('Du kan skrive navn og adresse selv.', 'You can enter the name and address manually.')}`
            : t(
                'Vi fikk ikke slått opp nummeret. Du kan skrive navn og adresse selv.',
                'Could not look up the number. You can enter the name and address manually.',
              );
        updateBuyerContext(ctx);
      });
  };
  if (delayMs > 0) {
    // A brief pause, so pasting a number costs one request and not nine.
    buyerLookupTimer = setTimeout(run, delayMs);
  } else {
    run();
  }
}

export function wireBuyerLookup(ctx: FakturaContext): void {
  for (const kind of ['input', 'change']) {
    ctx.dom.manualBuyerFields.addEventListener(kind, (event) => {
      if (
        !(event.target instanceof HTMLInputElement || event.target instanceof HTMLSelectElement)
      ) {
        return;
      }
      const fieldName = event.target.getAttribute('data-buyer-field');
      if (fieldName === null || !isManualBuyerField(fieldName)) return;
      ctx.state.buyerDraft[fieldName] = event.target.value;
      if (fieldName === 'buyer_orgnr' && kind === 'input') {
        lookupBuyerOrgnr(ctx, event.target.value, 250);
      }
    });
  }
}

export function currentBuyerSnapshot(ctx: FakturaContext): BuyerSnapshot {
  const party = selectedParty(ctx);
  const isBusiness =
    ctx.dom.form.querySelector<HTMLInputElement>('[name="buyer_is_business"]')?.checked ?? true;
  if (party !== null) {
    return {
      partyId: party.id,
      name: party.name,
      orgnr: party.orgnr ?? '',
      addressLine: party.address_line ?? '',
      postalCode: party.postal_code ?? '',
      city: party.city ?? '',
      country: party.country || 'NO',
      isBusiness,
    };
  }
  return {
    partyId: null,
    name: getBuyerField(ctx, 'buyer_name'),
    orgnr: getBuyerField(ctx, 'buyer_orgnr'),
    addressLine: getBuyerField(ctx, 'buyer_address_line'),
    postalCode: getBuyerField(ctx, 'buyer_postal_code'),
    city: getBuyerField(ctx, 'buyer_city'),
    country: getBuyerField(ctx, 'buyer_country') || 'NO',
    isBusiness,
    deletedOn: ctx.state.registered?.deleted_on ?? null,
    bankrupt: ctx.state.registered?.bankrupt ?? false,
    underLiquidation: ctx.state.registered?.under_liquidation ?? false,
  };
}

export function updateNoteSummary(ctx: FakturaContext): void {
  const text = value(ctx.dom.form, 'note');
  if (text === '') {
    ctx.dom.noteSummary.textContent = t('Valgfritt', 'Optional');
    return;
  }
  const firstLine = text.split(/\r?\n/).find((line) => line.trim() !== '')?.trim() ?? '';
  ctx.dom.noteSummary.textContent = firstLine.length > 56 ? `${firstLine.slice(0, 55)}…` : firstLine;
}

export function updateInternalNoteSummary(ctx: FakturaContext): void {
  const text = value(ctx.dom.form, 'internal_note');
  if (text === '') {
    ctx.dom.internalNoteSummary.textContent = t('Kun for dere', 'Internal only');
    return;
  }
  const firstLine = text.split(/\r?\n/).find((line) => line.trim() !== '')?.trim() ?? '';
  ctx.dom.internalNoteSummary.textContent =
    firstLine.length > 56 ? `${firstLine.slice(0, 55)}…` : firstLine;
}

export function updateAdvancedSummary(ctx: FakturaContext): void {
  const summary = summarizeAdvancedSettings({
    deliveryPlace: value(ctx.dom.form, 'delivery_place'),
    currencyCode: value(ctx.dom.form, 'currency_code') || 'NOK',
    language: value(ctx.dom.form, 'language') || 'nb',
    discountMode: value(ctx.dom.form, 'document_discount_mode') || 'none',
    discountValue: value(ctx.dom.form, 'document_discount_value'),
    kidEnabled: kidWanted(ctx.dom),
    kidManual: ctx.state.kidManual,
    isBusiness: ctx.dom.form.querySelector<HTMLInputElement>('[name="buyer_is_business"]')?.checked ?? true,
    reverseCharge:
      ctx.dom.form.querySelector<HTMLInputElement>('[name="reverse_charge"]')?.checked ?? false,
    orderReference: value(ctx.dom.form, 'order_reference'),
    pdfStyle: ctx.actions.selectedFormPdfStyle(),
  });
  const activeChips = [...summary.activeChips];
  const projectSelect = document.getElementById('invoice-project') as HTMLSelectElement | null;
  if (projectSelect !== null && projectSelect.value !== '') {
    const selectedLabel = projectSelect.selectedOptions[0]?.textContent?.trim() ?? '';
    if (selectedLabel) {
      activeChips.push(t(`Prosjekt: ${selectedLabel}`, `Project: ${selectedLabel}`));
    }
  }
  ctx.dom.advancedActiveChips.replaceChildren(
    ...activeChips.map((label) => {
      const chip = document.createElement('span');
      chip.className = 'adv-chip';
      chip.textContent = label;
      return chip;
    }),
  );
  show(ctx.dom.advancedActiveChips, activeChips.length > 0);
  ctx.dom.advancedDefaultsSummary.textContent = summary.defaultsText;
  show(ctx.dom.advancedDefaultsSummary, summary.defaultsText !== '');
}

/**
 * Synchronize the Posten-style buyer pill, completion checkmark, «Lagre som kunde»
 * toggle, manual editor drawer, and reference hint from the current form values.
 */
export function updateBuyerContext(ctx: FakturaContext): void {
  const party = selectedParty(ctx);
  const snapshot = currentBuyerSnapshot(ctx);
  const status = evaluateBuyerCompleteness(snapshot);

  const showSearch = ctx.state.buyerSearchOpen || (!status.hasAnyData && !ctx.state.buyerEditOpen);
  const showSummary = status.hasAnyData && !ctx.state.buyerSearchOpen;

  show(ctx.dom.buyerSearchBar, showSearch);
  show(ctx.dom.buyerSummaryCard, showSummary);
  show(el('#manual-buyer'), ctx.state.buyerEditOpen);
  syncManualBuyerDom(ctx);
  show(ctx.dom.buyerManualNote, ctx.state.buyerEditOpen && ctx.state.buyerEditedFromSaved);
  show(ctx.dom.buyerSaveWrap, party === null && (status.hasAnyData || ctx.state.buyerEditOpen));

  ctx.dom.buyerPill.dataset.tone = showSearch ? 'empty' : status.tone;
  ctx.dom.buyerStatusMark.dataset.tone = status.complete ? 'ok' : 'warn';
  const markOk = ctx.dom.buyerStatusMark.querySelector<HTMLSpanElement>('.buyer-mark-ok');
  const markWarn = ctx.dom.buyerStatusMark.querySelector<HTMLSpanElement>('.buyer-mark-warn');
  if (markOk) markOk.hidden = !status.complete;
  if (markWarn) markWarn.hidden = status.complete;
  ctx.dom.buyerStatusSr.textContent = status.complete
    ? t('Kjøper er komplett', 'Buyer is complete')
    : (status.issueLabel ?? t('Kjøper mangler opplysninger', 'Buyer details incomplete'));

  ctx.dom.buyerPillName.textContent = snapshot.name.trim() || t('Uten navn', 'No name');
  const orgText = formatBuyerOrgnr(snapshot.orgnr);
  ctx.dom.buyerPillOrgnr.textContent = orgText;
  show(ctx.dom.buyerPillOrgnr, orgText !== '');

  const addrText = formatBuyerAddressLine(snapshot);
  ctx.dom.buyerPillAddress.textContent = addrText;
  show(ctx.dom.buyerPillAddress, addrText !== '');

  if (!status.complete && status.issueLabel !== null) {
    ctx.dom.buyerPillTag.textContent = status.issueLabel;
    ctx.dom.buyerPillTag.dataset.tone = 'warn';
    show(ctx.dom.buyerPillTag, true);
  } else if (party !== null) {
    ctx.dom.buyerPillTag.textContent = t('Lagret kunde', 'Saved customer');
    delete ctx.dom.buyerPillTag.dataset.tone;
    show(ctx.dom.buyerPillTag, true);
  } else if (!snapshot.isBusiness && digitsOf(snapshot.orgnr).length === 0) {
    ctx.dom.buyerPillTag.textContent = t('Privatperson', 'Private individual');
    delete ctx.dom.buyerPillTag.dataset.tone;
    show(ctx.dom.buyerPillTag, true);
  } else {
    show(ctx.dom.buyerPillTag, false);
  }

  ctx.dom.buyerEditBtn.setAttribute('aria-expanded', String(ctx.state.buyerEditOpen));
  ctx.dom.buyerEditBtn.textContent = ctx.state.buyerEditOpen ? t('Lukk', 'Close') : t('Endre', 'Edit');

  const refRequired = party?.reference_required === true;
  show(ctx.dom.buyerRefOptional, !refRequired);
  ctx.dom.buyerRefHint.textContent = refRequired
    ? t(
        'Kunden krever referanse. Fakturaen kan ikke utstedes uten.',
        'This customer requires a reference. The invoice cannot be issued without one.',
      )
    : '';
  show(ctx.dom.buyerRefHint, refRequired);
  syncBuyerContactSuggestions(ctx, party?.id ?? null);
  syncContactChipActiveState(ctx);

  if (ctx.dom.partyNote.dataset.saveError !== 'true') {
    if (party !== null && !status.complete) {
      ctx.dom.partyNote.dataset.tone = 'warn';
      ctx.dom.partyNote.textContent = t(
        `${party.name} mangler både organisasjonsnummer og adresse. Trykk «Endre» for å fylle inn på denne fakturaen, eller oppdater under Kunder og leverandører.`,
        `${party.name} has neither an organisation number nor an address. Press "Edit" to fill it in for this invoice, or update under Customers and suppliers.`,
      );
      show(ctx.dom.partyNote, true);
    } else {
      show(ctx.dom.partyNote, false);
    }
  }

  ctx.actions.updateCopyPrevious();
  ctx.actions.syncAutoKidForPaymentContext();
  updateAdvancedSummary(ctx);
}

export function closeBuyerResults(ctx: FakturaContext): void {
  clearTimeout(ctx.state.buyerSearchTimer);
  ctx.state.buyerSearchTicket += 1;
  ctx.dom.buyerResults.hidden = true;
  ctx.dom.buyerSearchInput.setAttribute('aria-expanded', 'false');
  ctx.dom.buyerSearchInput.removeAttribute('aria-activedescendant');
  ctx.state.buyerActiveIndex = -1;
}

export function applySelectedParty(ctx: FakturaContext, party: Party): void {
  cancelBuyerOrgnrLookup();
  delete ctx.dom.partyNote.dataset.saveError;
  ctx.dom.partySelect.value = String(party.id);
  ctx.state.registered = null;
  ctx.state.buyerEditOpen = false;
  ctx.state.buyerSearchOpen = false;
  ctx.state.buyerEditedFromSaved = false;
  ctx.dom.buyerSearchInput.value = '';
  closeBuyerResults(ctx);
  ctx.dom.partySelect.dispatchEvent(new Event('change'));
}

export function applySelectedRegisterUnit(ctx: FakturaContext, unit: RegisteredUnit): void {
  cancelBuyerOrgnrLookup();
  delete ctx.dom.partyNote.dataset.saveError;
  ctx.dom.partySelect.value = '';
  ctx.state.untouchedPartyId = undefined;
  delete ctx.state.untouched.buyer_name;
  delete ctx.state.untouched.buyer_orgnr;
  delete ctx.state.untouched.buyer_address_line;
  delete ctx.state.untouched.buyer_postal_code;
  delete ctx.state.untouched.buyer_city;
  setBuyerField(ctx, 'buyer_orgnr', unit.orgnr);
  setBuyerField(ctx, 'buyer_name', unit.name);
  setBuyerField(ctx, 'buyer_address_line', unit.address_line ?? '');
  setBuyerField(ctx, 'buyer_postal_code', unit.postal_code ?? '');
  setBuyerField(ctx, 'buyer_city', unit.city ?? '');
  setBuyerField(ctx, 'buyer_country', unit.country || 'NO');
  setChecked(ctx.dom, 'buyer_is_business', true);
  ctx.state.registered = unit;
  ctx.dom.orgnrHint.textContent = describe(unit);
  ctx.state.buyerEditOpen = false;
  ctx.state.buyerSearchOpen = false;
  ctx.state.buyerEditedFromSaved = false;
  ctx.dom.buyerSearchInput.value = '';
  closeBuyerResults(ctx);
  updateBuyerContext(ctx);
}

export function openManualBuyerEdit(ctx: FakturaContext): void {
  delete ctx.dom.partyNote.dataset.saveError;
  const party = selectedParty(ctx);
  if (party !== null) {
    setBuyerField(ctx, 'buyer_name', party.name);
    setBuyerField(ctx, 'buyer_orgnr', party.orgnr ?? '');
    setBuyerField(ctx, 'buyer_address_line', party.address_line ?? '');
    setBuyerField(ctx, 'buyer_postal_code', party.postal_code ?? '');
    setBuyerField(ctx, 'buyer_city', party.city ?? '');
    setBuyerField(ctx, 'buyer_country', party.country || 'NO');
    ctx.dom.partySelect.value = '';
    ctx.state.buyerEditedFromSaved = true;
  }
  ctx.state.buyerEditOpen = true;
  ctx.state.buyerSearchOpen = false;
  closeBuyerResults(ctx);
  updateBuyerContext(ctx);
  ctx.dom.manualBuyerFields
    .querySelector<HTMLInputElement>('[data-buyer-field="buyer_orgnr"]')
    ?.focus();
}

export function highlightBuyerOption(ctx: FakturaContext, index: number): void {
  ctx.state.buyerActiveIndex = index;
  const nodes = ctx.dom.buyerResults.querySelectorAll<HTMLButtonElement>('.buyer-option');
  nodes.forEach((node, idx) => {
    const selected = idx === index;
    node.setAttribute('aria-selected', String(selected));
    if (selected) {
      ctx.dom.buyerSearchInput.setAttribute('aria-activedescendant', node.id);
      node.scrollIntoView({ block: 'nearest' });
    }
  });
  if (index < 0) ctx.dom.buyerSearchInput.removeAttribute('aria-activedescendant');
}

export function renderBuyerDropdown(ctx: FakturaContext, 
  savedMatches: readonly Party[],
  registerMatches: readonly RegisteredUnit[],
  loadingRegister: boolean,
  registerError: string | null,
  query: string,
): void {
  ctx.dom.buyerResults.replaceChildren();
  ctx.state.buyerOptions = [];
  ctx.state.buyerActiveIndex = -1;

  const addGroupLabel = (text: string): void => {
    const heading = document.createElement('div');
    heading.className = 'buyer-group-label';
    heading.setAttribute('role', 'presentation');
    heading.textContent = text;
    ctx.dom.buyerResults.append(heading);
  };

  const addOptionButton = (
    item: BuyerOptionItem,
    name: string,
    orgnr: string | null,
    address: string,
    badge: string | null,
  ): void => {
    const idx = ctx.state.buyerOptions.length;
    ctx.state.buyerOptions.push(item);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.role = 'option';
    btn.id = `buyer-opt-${idx}`;
    btn.className = 'buyer-option';
    btn.setAttribute('aria-selected', 'false');

    const top = document.createElement('span');
    top.className = 'buyer-option-top';
    const nameEl = document.createElement('span');
    nameEl.className = 'buyer-option-name';
    nameEl.textContent = name;
    nameEl.setAttribute('data-no-translate', '');
    top.append(nameEl);

    if (orgnr) {
      const orgEl = document.createElement('span');
      orgEl.className = 'buyer-option-orgnr';
      orgEl.textContent = formatBuyerOrgnr(orgnr);
      top.append(orgEl);
    }
    if (badge) {
      const badgeEl = document.createElement('span');
      badgeEl.className = 'buyer-option-badge';
      badgeEl.textContent = badge;
      top.append(badgeEl);
    }
    btn.append(top);

    if (address !== '') {
      const sub = document.createElement('span');
      sub.className = 'buyer-option-sub';
      sub.textContent = address;
      sub.setAttribute('data-no-translate', '');
      btn.append(sub);
    }

    btn.addEventListener('mousedown', (event) => {
      event.preventDefault();
    });
    btn.addEventListener('click', () => {
      if (item.kind === 'party' && item.party) applySelectedParty(ctx, item.party);
      else if (item.kind === 'unit' && item.unit) applySelectedRegisterUnit(ctx, item.unit);
    });
    ctx.dom.buyerResults.append(btn);
  };

  if (savedMatches.length > 0) {
    addGroupLabel(t('Lagrede kunder', 'Saved customers'));
    for (const party of savedMatches) {
      const addr = formatBuyerAddressLine({
        addressLine: party.address_line ?? '',
        postalCode: party.postal_code ?? '',
        city: party.city ?? '',
        country: party.country || 'NO',
      });
      addOptionButton(
        { kind: 'party', party },
        party.name,
        party.orgnr,
        addr,
        t('Kunde', 'Customer'),
      );
    }
  }

  if (registerMatches.length > 0) {
    addGroupLabel('Enhetsregisteret');
    for (const unit of registerMatches) {
      const addr = formatBuyerAddressLine({
        addressLine: unit.address_line ?? '',
        postalCode: unit.postal_code ?? '',
        city: unit.city ?? '',
        country: unit.country || 'NO',
      });
      const warnTag = unit.deleted_on
        ? t('Slettet', 'Deleted')
        : unit.bankrupt
          ? t('Konkurs', 'Bankrupt')
          : null;
      addOptionButton({ kind: 'unit', unit }, unit.name, unit.orgnr, addr, warnTag);
    }
  } else if (loadingRegister) {
    const note = document.createElement('p');
    note.className = 'buyer-results-note';
    note.textContent = t('Søker i Enhetsregisteret …', 'Searching Enhetsregisteret …');
    ctx.dom.buyerResults.append(note);
  } else if (registerError !== null) {
    const note = document.createElement('p');
    note.className = 'buyer-results-note';
    note.textContent = registerError;
    ctx.dom.buyerResults.append(note);
  }

  if (ctx.state.buyerOptions.length === 0 && !loadingRegister && registerError === null) {
    const note = document.createElement('p');
    note.className = 'buyer-results-note';
    note.textContent =
      query.trim().length < 2
        ? t(
            'Skriv minst to tegn for å søke i Enhetsregisteret, eller trykk «Skriv selv».',
            'Type at least two characters to search Enhetsregisteret, or press "Enter manually".',
          )
        : t(
            'Ingen treff. Trykk «Skriv selv» for å legge inn kjøperen manuelt.',
            'No matches. Press "Enter manually" to enter the buyer yourself.',
          );
    ctx.dom.buyerResults.append(note);
  }

  ctx.dom.buyerResults.hidden = false;
  ctx.dom.buyerSearchInput.setAttribute('aria-expanded', 'true');
}

export function triggerBuyerSearch(ctx: FakturaContext): void {
  const query = ctx.dom.buyerSearchInput.value.trim();
  const savedMatches = filterSavedParties(ctx.state.parties, query, 6);
  clearTimeout(ctx.state.buyerSearchTimer);
  if (query.length < 2) {
    ctx.state.buyerSearchTicket += 1;
    if (savedMatches.length > 0 || query.length > 0) {
      renderBuyerDropdown(ctx, savedMatches, [], false, null, query);
    } else {
      closeBuyerResults(ctx);
    }
    return;
  }

  renderBuyerDropdown(ctx, savedMatches, [], true, null, query);
  const ticket = ++ctx.state.buyerSearchTicket;
  ctx.state.buyerSearchTimer = setTimeout(() => {
    void searchUnits(query, 8)
      .then((units) => {
        if (ticket !== ctx.state.buyerSearchTicket) return;
        const uniqueUnits = dedupeRegisterHits(units, ctx.state.parties);
        renderBuyerDropdown(ctx, savedMatches, uniqueUnits, false, null, query);
      })
      .catch(() => {
        if (ticket !== ctx.state.buyerSearchTicket) return;
        renderBuyerDropdown(ctx, 
          savedMatches,
          [],
          false,
          t(
            'Fikk ikke kontakt med Enhetsregisteret. Du kan trykke «Skriv selv».',
            'Could not reach Enhetsregisteret. You can press "Enter manually".',
          ),
          query,
        );
      });
  }, 220);
}

export function wireBuyerCombobox(ctx: FakturaContext): void {
  ctx.dom.buyerSearchInput.addEventListener('focus', () => {
    if (ctx.state.parties.length > 0 || ctx.dom.buyerSearchInput.value.trim().length >= 2) {
      triggerBuyerSearch(ctx);
    }
  });

  ctx.dom.buyerSearchInput.addEventListener('input', () => {
    triggerBuyerSearch(ctx);
  });

  ctx.dom.buyerSearchInput.addEventListener('keydown', (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      if (!ctx.dom.buyerResults.hidden) {
        event.preventDefault();
        closeBuyerResults(ctx);
      } else if (ctx.state.buyerSearchOpen && evaluateBuyerCompleteness(currentBuyerSnapshot(ctx)).hasAnyData) {
        event.preventDefault();
        ctx.state.buyerSearchOpen = false;
        updateBuyerContext(ctx);
      }
      return;
    }
    if (ctx.dom.buyerResults.hidden || ctx.state.buyerOptions.length === 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      highlightBuyerOption(ctx, (ctx.state.buyerActiveIndex + 1) % ctx.state.buyerOptions.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      highlightBuyerOption(ctx, 
        ctx.state.buyerActiveIndex <= 0 ? ctx.state.buyerOptions.length - 1 : ctx.state.buyerActiveIndex - 1,
      );
    } else if (event.key === 'Enter' && ctx.state.buyerActiveIndex >= 0) {
      event.preventDefault();
      const chosen = ctx.state.buyerOptions[ctx.state.buyerActiveIndex];
      if (chosen?.kind === 'party' && chosen.party) applySelectedParty(ctx, chosen.party);
      else if (chosen?.kind === 'unit' && chosen.unit) applySelectedRegisterUnit(ctx, chosen.unit);
    }
  });

  document.addEventListener('click', (event) => {
    if (event.target instanceof Node && !ctx.dom.buyerPill.contains(event.target)) {
      closeBuyerResults(ctx);
      if (ctx.state.buyerSearchOpen && evaluateBuyerCompleteness(currentBuyerSnapshot(ctx)).hasAnyData) {
        ctx.state.buyerSearchOpen = false;
        updateBuyerContext(ctx);
      }
    }
  });

  ctx.dom.buyerManualOpenBtn.addEventListener('click', () => {
    openManualBuyerEdit(ctx);
  });

  ctx.dom.buyerEditBtn.addEventListener('click', () => {
    if (ctx.state.buyerEditOpen) {
      ctx.state.buyerEditOpen = false;
      updateBuyerContext(ctx);
    } else {
      openManualBuyerEdit(ctx);
    }
  });

  ctx.dom.buyerDoneBtn.addEventListener('click', () => {
    ctx.state.buyerEditOpen = false;
    ctx.state.buyerSearchOpen = false;
    updateBuyerContext(ctx);
  });

  ctx.dom.buyerChangeBtn.addEventListener('click', () => {
    ctx.state.buyerEditOpen = false;
    ctx.state.buyerSearchOpen = true;
    ctx.dom.buyerSearchInput.value = '';
    updateBuyerContext(ctx);
    ctx.dom.buyerSearchInput.focus();
    if (ctx.state.parties.length > 0) triggerBuyerSearch(ctx);
  });
}

export function addPartyOption(ctx: FakturaContext, party: Party): void {
  const option = document.createElement('option');
  option.value = String(party.id);
  option.textContent = party.orgnr === null ? party.name : `${party.name} (${party.orgnr})`;
  ctx.dom.partySelect.append(option);
}

/**
 * Register the typed-in buyer as a customer, when asked to.
 *
 * Runs before the draft is saved so the invoice can carry `party_id` and the
 * ledger gets a kundereskontro entry, and a customer added afterwards would leave
 * this document pointing at nobody.
 *
 * Failure here is reported and stepped over. Not being able to save a name for
 * next time is no reason to lose the invoice being written now.
 */
export async function registerBuyer(ctx: FakturaContext): Promise<void> {
  const wanted = ctx.dom.form.querySelector<HTMLInputElement>('[name="save_party"]');
  if (wanted === null || !wanted.checked || ctx.dom.partySelect.value !== '') return;
  const name = getBuyerField(ctx, 'buyer_name');
  if (name === '') return;
  try {
    const buyerLang = value(ctx.dom.form, 'language') === 'en' ? 'en' : null;
    const party = await createParty(ctx.state.company.id, {
      party_type: 'kunde',
      name,
      orgnr: blankBuyerField(ctx, 'buyer_orgnr'),
      address_line: blankBuyerField(ctx, 'buyer_address_line'),
      postal_code: blankBuyerField(ctx, 'buyer_postal_code'),
      city: blankBuyerField(ctx, 'buyer_city'),
      country: blankBuyerField(ctx, 'buyer_country') ?? 'NO',
      invoice_language: buyerLang,
    });
    ctx.state.parties.push(party);
    addPartyOption(ctx, party);
    ctx.actions.populateRecurringParties();
    ctx.dom.partySelect.value = String(party.id);
    wanted.checked = false;
    updateBuyerContext(ctx);
  } catch (error: unknown) {
    wanted.checked = false;
    ctx.dom.partyNote.dataset.tone = 'warn';
    ctx.dom.partyNote.dataset.saveError = 'true';
    ctx.dom.partyNote.textContent =
      (error instanceof ApiError
        ? error.message
        : t('Vi fikk ikke lagret kunden.', 'Could not save the customer.')) +
      t(
        ' Fakturaen lagres likevel med kjøperen slik du skrev den.',
        ' The invoice will still be saved with the buyer details you entered.',
      );
    show(ctx.dom.partyNote, true);
  }
}

export function bindCustomerEvents(ctx: FakturaContext): void {
  ctx.dom.partySelect.addEventListener('change', () => {
    ctx.state.untouchedPartyId = undefined;
    const party = selectedParty(ctx);
    if (party !== null) {
      setChecked(ctx.dom, 'buyer_is_business', party.orgnr !== null);
      if (party.invoice_language === 'en' || party.invoice_language === 'nb') {
        setField(ctx.dom, 'language', party.invoice_language);
        ctx.widgets.syncSpellcheck();
      }
    }
    // The customer's standing reference, but never over something typed: only
    // an empty field, or one still holding the previous customer's default,
    // is the form's to fill.
    const typedReference = blank(ctx.dom, 'buyer_reference');
    if (typedReference === null || typedReference === ctx.state.inheritedReference) {
      ctx.state.inheritedReference = party?.default_buyer_reference ?? null;
      setField(ctx.dom, 'buyer_reference', ctx.state.inheritedReference ?? '');
    }
    const typedOrder = blank(ctx.dom, 'order_reference');
    if (typedOrder === null || typedOrder === ctx.state.inheritedOrderReference) {
      ctx.state.inheritedOrderReference = party?.default_order_reference ?? null;
      setField(ctx.dom, 'order_reference', ctx.state.inheritedOrderReference ?? '');
    }
    updateBuyerContext(ctx);
  });

  wireBuyerLookup(ctx);

  wireBuyerCombobox(ctx);

  for (const kind of ['input', 'change']) {
    ctx.dom.buyerRefInput.addEventListener(kind, () => {
      syncContactChipActiveState(ctx);
    });
  }
}
