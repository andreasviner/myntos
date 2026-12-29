/**
 * Step 2 state and UI for recurring invoices: selecting one or more customers,
 * creating a new customer manually inline, and managing per-customer email
 * recipients with CRM contact quick-pick chips.
 */
import { ApiError, createParty, type Party } from '../api';
import { listCrmContacts, type PartyContact } from '../api_erp';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { sortPartyContacts } from './buyer_contacts';
import type { FakturaContext } from './state';

export interface SelectedRecurringCustomer {
  partyId: number;
  name: string;
  orgnr: string | null;
  recipientEmail: string;
}

let selectedCustomers: SelectedRecurringCustomer[] = [];
let showEmailInputs = false;
let onCustomersChanged: (() => void) | null = null;
let refContactsTicket = 0;

export function getSelectedRecurringCustomers(): readonly SelectedRecurringCustomer[] {
  return selectedCustomers;
}

/** If the user picked a customer in the dropdown and pressed Next without clicking Add, include it. */
export function commitPendingDropdownCustomer(ctx: FakturaContext): void {
  if (selectedCustomers.length > 0) return;
  const id = Number(ctx.dom.recurringPartySelect.value);
  if (!id) return;
  const party = ctx.state.parties.find((p) => p.id === id);
  if (party) addPartyToSelection(ctx, party);
}

export function setRecurringEmailVisible(ctx: FakturaContext, visible: boolean): void {
  if (showEmailInputs === visible) return;
  showEmailInputs = visible;
  renderSelectedCustomers(ctx);
}

export function resetSelectedRecurringCustomers(ctx: FakturaContext): void {
  selectedCustomers = [];
  closeNewCustomerPanel();
  populateRecurringParties(ctx);
  renderSelectedCustomers(ctx);
  syncSingleCustomerRefChips(ctx);
}

export function setSelectedRecurringCustomers(
  ctx: FakturaContext,
  entries: SelectedRecurringCustomer[],
): void {
  selectedCustomers = entries.map((item) => ({ ...item }));
  closeNewCustomerPanel();
  populateRecurringParties(ctx);
  renderSelectedCustomers(ctx);
  syncSingleCustomerRefChips(ctx);
}

export function populateRecurringParties(ctx: FakturaContext): void {
  const select = ctx.dom.recurringPartySelect;
  const previous = select.value;
  select.replaceChildren();

  if (ctx.state.parties.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = t('Ingen registrerte kunder ennå', 'No registered customers yet');
    select.append(opt);
    return;
  }

  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = t('Velg kunde fra registeret …', 'Choose customer from register …');
  select.append(placeholder);

  const chosenIds = new Set(selectedCustomers.map((item) => item.partyId));
  for (const party of ctx.state.parties) {
    const opt = document.createElement('option');
    opt.value = String(party.id);
    const base = party.orgnr === null ? party.name : `${party.name} (${party.orgnr})`;
    opt.textContent = chosenIds.has(party.id) ? `${base} (${t('lagt til', 'added')})` : base;
    opt.disabled = chosenIds.has(party.id);
    select.append(opt);
  }

  if (previous && !chosenIds.has(Number(previous))) {
    select.value = previous;
  } else {
    select.value = '';
  }
}

function fetchPartyContacts(
  ctx: FakturaContext,
  partyId: number,
  onReady: (contacts: PartyContact[]) => void,
): void {
  const companyId = ctx.state.company?.id;
  if (companyId === undefined) return;
  if (ctx.state.partyContactsCompanyId !== companyId) {
    ctx.state.partyContactsCache.clear();
    ctx.state.partyContactsCompanyId = companyId;
  }
  const cached = ctx.state.partyContactsCache.get(partyId);
  if (cached !== undefined) {
    onReady(cached);
    return;
  }
  void listCrmContacts(companyId, { party_id: partyId })
    .then((contacts) => {
      if (ctx.state.company?.id !== companyId) return;
      ctx.state.partyContactsCache.set(partyId, contacts);
      onReady(contacts);
    })
    .catch(() => {
      // CRM contacts are an optional convenience; never surface an error.
    });
}

function syncSingleCustomerRefChips(ctx: FakturaContext): void {
  const picks = el<HTMLDivElement>('#recurring-ref-picks');
  const chips = el<HTMLDivElement>('#recurring-ref-chips');
  const refInput = el<HTMLInputElement>('#recurring-buyer-reference');
  chips.replaceChildren();
  show(picks, false);

  if (selectedCustomers.length !== 1) {
    refContactsTicket += 1;
    return;
  }
  const targetId = selectedCustomers[0].partyId;
  const ticket = ++refContactsTicket;
  fetchPartyContacts(ctx, targetId, (contacts) => {
    if (ticket !== refContactsTicket) return;
    if (selectedCustomers.length !== 1 || selectedCustomers[0].partyId !== targetId) return;
    const sorted = sortPartyContacts(contacts);
    chips.replaceChildren();
    for (const contact of sorted) {
      const fullName = contact.full_name.trim();
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'rec-contact-chip';
      chip.textContent = fullName;
      chip.setAttribute(
        'aria-pressed',
        String(refInput.value.trim().toLocaleLowerCase('nb') === fullName.toLocaleLowerCase('nb')),
      );
      chip.addEventListener('click', () => {
        refInput.value = fullName;
        syncSingleCustomerRefChips(ctx);
        refInput.focus();
      });
      chips.append(chip);
    }
    show(picks, sorted.length > 0);
  });
}

function renderEmailChipsInto(
  entry: SelectedRecurringCustomer,
  input: HTMLInputElement,
  chipsBox: HTMLDivElement,
  contacts: readonly PartyContact[],
): void {
  const withEmail = sortPartyContacts(contacts).filter((c) => (c.email ?? '').trim() !== '');
  chipsBox.replaceChildren();
  for (const contact of withEmail) {
    const email = (contact.email ?? '').trim();
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'rec-cust-chip';
    chip.textContent = `${contact.full_name.trim()} (${email})`;
    chip.setAttribute(
      'aria-pressed',
      String(entry.recipientEmail.trim().toLowerCase() === email.toLowerCase()),
    );
    chip.addEventListener('click', () => {
      entry.recipientEmail = email;
      input.value = email;
      renderEmailChipsInto(entry, input, chipsBox, contacts);
      input.focus();
    });
    chipsBox.append(chip);
  }
  show(chipsBox, withEmail.length > 0);
}

export function renderSelectedCustomers(ctx: FakturaContext): void {
  const list = el<HTMLUListElement>('#recurring-selected-list');
  const empty = el('#recurring-selected-empty');
  const countEl = el('#recurring-selected-count');

  const count = selectedCustomers.length;
  if (count === 0) {
    countEl.textContent = t('Ingen valgt ennå', 'None selected yet');
  } else if (count === 1) {
    countEl.textContent = selectedCustomers[0].name;
  } else {
    countEl.textContent = t(
      `${selectedCustomers[0].name} + ${count - 1} til`,
      `${selectedCustomers[0].name} + ${count - 1} more`,
    );
  }
  const part2 = document.querySelector<HTMLDetailsElement>('#recurring-part-2');
  if (part2) {
    if (count > 0) part2.dataset.done = 'true';
    else delete part2.dataset.done;
  }
  show(empty, count === 0);
  show(list, count > 0);

  list.replaceChildren();
  for (const entry of selectedCustomers) {
    const li = document.createElement('li');
    li.className = 'rec-cust-card';

    const head = document.createElement('div');
    head.className = 'rec-cust-card-head';

    const ident = document.createElement('div');
    ident.className = 'rec-cust-ident';
    const nameEl = document.createElement('strong');
    nameEl.textContent = entry.name;
    nameEl.setAttribute('data-no-translate', '');
    const metaEl = document.createElement('span');
    metaEl.className = 'rec-cust-meta';
    metaEl.textContent =
      entry.orgnr !== null
        ? t(`Org.nr. ${entry.orgnr}`, `Org. no. ${entry.orgnr}`)
        : t('Privatperson', 'Private individual');
    ident.append(nameEl, metaEl);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn-link';
    removeBtn.textContent = t('Fjern', 'Remove');
    removeBtn.addEventListener('click', () => {
      selectedCustomers = selectedCustomers.filter((item) => item.partyId !== entry.partyId);
      populateRecurringParties(ctx);
      renderSelectedCustomers(ctx);
      syncSingleCustomerRefChips(ctx);
      onCustomersChanged?.();
    });

    head.append(ident, removeBtn);
    li.append(head);

    if (showEmailInputs) {
      const emailRow = document.createElement('div');
      emailRow.className = 'rec-cust-email-row';

      const emailLabel = document.createElement('label');
      emailLabel.className = 'rec-cust-email-label';
      const inputId = `rec-cust-email-${entry.partyId}`;
      emailLabel.htmlFor = inputId;
      emailLabel.textContent = t('Mottakerens e-post', 'Recipient email');

      const emailInput = document.createElement('input');
      emailInput.type = 'email';
      emailInput.id = inputId;
      emailInput.className = 'rec-cust-email-input';
      emailInput.maxLength = 254;
      emailInput.autocomplete = 'off';
      emailInput.placeholder = 'faktura@kunde.no';
      emailInput.value = entry.recipientEmail;

      const chipsBox = document.createElement('div');
      chipsBox.className = 'rec-cust-chips';
      chipsBox.hidden = true;

      emailInput.addEventListener('input', () => {
        entry.recipientEmail = emailInput.value.trim();
        onCustomersChanged?.();
      });

      emailRow.append(emailLabel, emailInput, chipsBox);
      li.append(emailRow);

      fetchPartyContacts(ctx, entry.partyId, (contacts) => {
        if (!document.contains(chipsBox)) return;
        renderEmailChipsInto(entry, emailInput, chipsBox, contacts);
      });
    }

    list.append(li);
  }
}

function addPartyToSelection(ctx: FakturaContext, party: Party, initialEmail = ''): void {
  if (selectedCustomers.some((item) => item.partyId === party.id)) return;
  const resolvedInitialEmail = initialEmail.trim() || (party.email ?? '').trim();
  const entry: SelectedRecurringCustomer = {
    partyId: party.id,
    name: party.name,
    orgnr: party.orgnr,
    recipientEmail: resolvedInitialEmail,
  };
  selectedCustomers.push(entry);
  populateRecurringParties(ctx);
  renderSelectedCustomers(ctx);
  syncSingleCustomerRefChips(ctx);
  onCustomersChanged?.();

  // If the customer has no saved Party.email and none was typed manually, fall back to CRM contacts.
  if (!resolvedInitialEmail) {
    fetchPartyContacts(ctx, party.id, (contacts) => {
      if (!selectedCustomers.includes(entry)) return;
      const primary = sortPartyContacts(contacts).find((c) => (c.email ?? '').trim() !== '');
      if (primary && entry.recipientEmail === '') {
        const email = (primary.email ?? '').trim();
        entry.recipientEmail = email;
        const existingInput = document.querySelector<HTMLInputElement>(
          `#rec-cust-email-${entry.partyId}`,
        );
        if (existingInput !== null && document.activeElement !== existingInput && existingInput.value === '') {
          existingInput.value = email;
          onCustomersChanged?.();
        } else if (existingInput === null) {
          renderSelectedCustomers(ctx);
        }
      }
    });
  }
}

function closeNewCustomerPanel(): void {
  const panel = el('#recurring-new-customer-panel');
  const toggle = el<HTMLButtonElement>('#recurring-new-customer-toggle');
  show(panel, false);
  delete panel.dataset.missing;
  toggle.setAttribute('aria-expanded', 'false');
  setStatus(el('#recurring-new-customer-status'), '');
}

export function prefillNewRecurringCustomer(details: {
  name: string;
  orgnr?: string | null;
  email?: string | null;
  addressLine?: string | null;
  postalCode?: string | null;
  city?: string | null;
}): void {
  const panel = el('#recurring-new-customer-panel');
  const toggle = el<HTMLButtonElement>('#recurring-new-customer-toggle');
  el<HTMLInputElement>('#recurring-new-cust-name').value = details.name;
  el<HTMLInputElement>('#recurring-new-cust-orgnr').value = details.orgnr ?? '';
  el<HTMLInputElement>('#recurring-new-cust-email').value = details.email ?? '';
  el<HTMLInputElement>('#recurring-new-cust-address').value = details.addressLine ?? '';
  el<HTMLInputElement>('#recurring-new-cust-postal').value = details.postalCode ?? '';
  el<HTMLInputElement>('#recurring-new-cust-city').value = details.city ?? '';
  show(panel, true);
  panel.dataset.missing = 'true';
  toggle.setAttribute('aria-expanded', 'true');
  setStatus(
    el('#recurring-new-customer-status'),
    t(
      `«${details.name}» finnes ikke i kunderegisteret ennå. Se over og trykk «Lagre og legg til kunde».`,
      `"${details.name}" is not in your customer register yet. Review and click "Save and add customer".`,
    ),
  );
}

function clearNewCustomerFields(): void {
  el<HTMLInputElement>('#recurring-new-cust-name').value = '';
  el<HTMLInputElement>('#recurring-new-cust-orgnr').value = '';
  el<HTMLInputElement>('#recurring-new-cust-email').value = '';
  el<HTMLInputElement>('#recurring-new-cust-address').value = '';
  el<HTMLInputElement>('#recurring-new-cust-postal').value = '';
  el<HTMLInputElement>('#recurring-new-cust-city').value = '';
}

export function bindRecurringCustomersEvents(
  ctx: FakturaContext,
  onChange: () => void,
): void {
  onCustomersChanged = onChange;

  const addSelectedFromDropdown = (): void => {
    const id = Number(ctx.dom.recurringPartySelect.value);
    if (!id) return;
    const party = ctx.state.parties.find((p) => p.id === id);
    if (!party) return;
    setStatus(ctx.dom.recurringFormStatus, '');
    addPartyToSelection(ctx, party);
  };

  el('#recurring-add-customer').addEventListener('click', addSelectedFromDropdown);

  el('#recurring-new-customer-toggle').addEventListener('click', () => {
    const panel = el('#recurring-new-customer-panel');
    const toggle = el<HTMLButtonElement>('#recurring-new-customer-toggle');
    const willOpen = panel.hidden;
    show(panel, willOpen);
    toggle.setAttribute('aria-expanded', String(willOpen));
    setStatus(el('#recurring-new-customer-status'), '');
    if (willOpen) el<HTMLInputElement>('#recurring-new-cust-name').focus();
  });

  el('#recurring-new-customer-cancel').addEventListener('click', () => {
    closeNewCustomerPanel();
    onCustomersChanged?.();
  });

  el('#recurring-new-customer-save').addEventListener('click', () => {
    const saveBtn = el<HTMLButtonElement>('#recurring-new-customer-save');
    if (saveBtn.disabled) return;
    const statusEl = el('#recurring-new-customer-status');
    setStatus(statusEl, '');
    const nameInput = el<HTMLInputElement>('#recurring-new-cust-name');
    const name = nameInput.value.trim();
    if (!name) {
      setStatus(statusEl, t('Skriv inn navnet på kunden.', 'Enter the customer name.'));
      nameInput.focus();
      return;
    }
    const orgnrDigits = el<HTMLInputElement>('#recurring-new-cust-orgnr').value.replace(/\s+/g, '');
    if (orgnrDigits !== '' && !/^\d{9}$/.test(orgnrDigits)) {
      setStatus(
        statusEl,
        t(
          'Organisasjonsnummer må ha nøyaktig 9 sifre (eller stå tomt for privatperson).',
          'Organisation number must be exactly 9 digits (or left blank for a private individual).',
        ),
      );
      el<HTMLInputElement>('#recurring-new-cust-orgnr').focus();
      return;
    }
    const email = el<HTMLInputElement>('#recurring-new-cust-email').value.trim();
    const addressLine = el<HTMLInputElement>('#recurring-new-cust-address').value.trim() || null;
    const postalCode = el<HTMLInputElement>('#recurring-new-cust-postal').value.trim() || null;
    const city = el<HTMLInputElement>('#recurring-new-cust-city').value.trim() || null;

    const companyId = ctx.state.company.id;
    saveBtn.disabled = true;
    void createParty(companyId, {
      party_type: 'kunde',
      name,
      orgnr: orgnrDigits || null,
      email: email || null,
      address_line: addressLine,
      postal_code: postalCode,
      city,
    })
      .then((created) => {
        if (ctx.state.company.id !== companyId) return;
        ctx.state.parties.push(created);
        ctx.actions.addPartyOption(created);
        addPartyToSelection(ctx, created, email);
        clearNewCustomerFields();
        closeNewCustomerPanel();
      })
      .catch((error: unknown) => {
        if (ctx.state.company.id !== companyId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke opprette kunden.', 'Could not create the customer.'),
        );
      })
      .finally(() => {
        saveBtn.disabled = false;
      });
  });
}
