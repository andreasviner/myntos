/**
 * CRM contact-person quick-pick helpers for «Deres referanse / kontaktperson»
 * on /faktura/.
 *
 * When a saved customer has registered contact persons under /crm/, we surface
 * them as one-click pill buttons directly beneath the buyer reference input.
 * Selecting a contact fills the reference without ever silently overwriting
 * an existing value or guessing which contact belongs on an invoice.
 */
import { listCrmContacts, type PartyContact } from '../api_erp';
import { show } from '../dom';
import { setField, value } from './dom';
import type { FakturaContext } from './state';

/** Sort contacts with primary contact first, then alphabetically (nb), skipping blanks. */
export function sortPartyContacts(contacts: readonly PartyContact[]): PartyContact[] {
  return contacts
    .filter((item) => item.full_name.trim() !== '')
    .slice()
    .sort((a, b) => {
      if (a.is_primary !== b.is_primary) return a.is_primary ? -1 : 1;
      return a.full_name.localeCompare(b.full_name, 'nb', { sensitivity: 'base' });
    });
}

/** Optional role subtitle shown inside a contact chip when set. */
export function formatContactChipMeta(contact: PartyContact): string | null {
  const role = (contact.role_title ?? '').trim();
  return role === '' ? null : role;
}

/** True when the current «Deres referanse» input matches this contact's name. */
export function matchesReferenceValue(contact: PartyContact, currentValue: string): boolean {
  const target = contact.full_name.trim().toLocaleLowerCase('nb');
  const current = currentValue.trim().toLocaleLowerCase('nb');
  return target !== '' && current === target;
}

/** Sync aria-pressed on rendered contact chips from the current reference input value. */
export function syncContactChipActiveState(ctx: FakturaContext): void {
  const current = value(ctx.dom.form, 'buyer_reference');
  for (const button of ctx.dom.buyerContactChips.querySelectorAll<HTMLButtonElement>(
    '.buyer-contact-chip',
  )) {
    const contactName = button.dataset.contactName ?? '';
    const active =
      contactName !== '' &&
      current.trim().toLocaleLowerCase('nb') === contactName.toLocaleLowerCase('nb');
    button.setAttribute('aria-pressed', String(active));
  }
}

function renderContactChips(ctx: FakturaContext, contacts: readonly PartyContact[]): void {
  const sorted = sortPartyContacts(contacts);
  if (sorted.length === 0) {
    ctx.dom.buyerContactChips.replaceChildren();
    show(ctx.dom.buyerContactPicks, false);
    return;
  }

  const current = value(ctx.dom.form, 'buyer_reference');
  const nodes = sorted.map((contact) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'buyer-contact-chip';
    const fullName = contact.full_name.trim();
    button.dataset.contactName = fullName;
    button.setAttribute('aria-pressed', String(matchesReferenceValue(contact, current)));

    const nameEl = document.createElement('span');
    nameEl.textContent = fullName;
    nameEl.setAttribute('data-no-translate', '');
    button.append(nameEl);

    const role = formatContactChipMeta(contact);
    if (role !== null) {
      const roleEl = document.createElement('span');
      roleEl.className = 'buyer-contact-chip-role';
      roleEl.textContent = `· ${role}`;
      button.append(roleEl);
    }

    button.addEventListener('click', () => {
      setField(ctx.dom, 'buyer_reference', fullName);
      ctx.state.inheritedReference = null;
      const field = ctx.dom.buyerRefInput.closest<HTMLElement>('.field');
      if (field?.dataset.source === 'ki') delete field.dataset.source;
      syncContactChipActiveState(ctx);
      ctx.dom.buyerRefInput.focus();
    });

    return button;
  });

  ctx.dom.buyerContactChips.replaceChildren(...nodes);
  show(ctx.dom.buyerContactPicks, true);
}

/**
 * Load (with per-company memoization) and display CRM contact-person chips for
 * the currently selected saved customer. Hides cleanly when no saved customer
 * is selected, when the customer has no CRM contacts, or if the CRM endpoint
 * is unavailable.
 */
export function syncBuyerContactSuggestions(ctx: FakturaContext, partyId: number | null): void {
  const companyId = ctx.state.company?.id;
  if (partyId === null || companyId === undefined) {
    ctx.state.partyContactsTicket += 1;
    ctx.dom.buyerContactChips.replaceChildren();
    show(ctx.dom.buyerContactPicks, false);
    return;
  }

  // Strict company isolation: never reuse cached contacts from another company.
  if (ctx.state.partyContactsCompanyId !== companyId) {
    ctx.state.partyContactsCache.clear();
    ctx.state.partyContactsCompanyId = companyId;
  }

  const cached = ctx.state.partyContactsCache.get(partyId);
  if (cached !== undefined) {
    ctx.state.partyContactsTicket += 1;
    renderContactChips(ctx, cached);
    return;
  }

  // Hide previous customer's chips while fetching the new customer's contacts.
  ctx.dom.buyerContactChips.replaceChildren();
  show(ctx.dom.buyerContactPicks, false);

  const ticket = ++ctx.state.partyContactsTicket;
  void listCrmContacts(companyId, { party_id: partyId })
    .then((contacts) => {
      if (ctx.state.company?.id !== companyId) return;
      ctx.state.partyContactsCache.set(partyId, contacts);
      if (ticket !== ctx.state.partyContactsTicket) return;
      if (ctx.dom.partySelect.value !== String(partyId)) return;
      renderContactChips(ctx, contacts);
    })
    .catch(() => {
      // CRM contacts are an optional convenience; never surface an error on /faktura/.
      if (ticket !== ctx.state.partyContactsTicket) return;
      ctx.dom.buyerContactChips.replaceChildren();
      show(ctx.dom.buyerContactPicks, false);
    });
}
