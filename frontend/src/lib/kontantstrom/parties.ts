import { ApiError, createParty, type Party } from '../api';
import { partiesMatching, resolveParty } from '../counterparty';
import { el } from '../dom';
import { currentDirection, type KontantstromContext } from './state';

export interface PartyComboboxController {
  partyChoice(): Party | null;
  setPartyText(text: string, party: Party | null): void;
  fillParties(): void;
  showPartyNote(): void;
  chosenParty(): Promise<number | null>;
}

export function createPartyCombobox(ctx: KontantstromContext): PartyComboboxController {
  /**
   * The registered party the box stands for, or `null` for a new name.
   *
   * What was picked counts only while the box still says its name; typing
   * over it is choosing again. Otherwise the text decides, by the rule in
   * lib/counterparty.ts.
   */
  function partyChoice(): Party | null {
    if (ctx.pickedParty !== null && ctx.partyInput.value.trim() === ctx.pickedParty.name) {
      return ctx.pickedParty;
    }
    return resolveParty(ctx.partyInput.value, ctx.parties, ctx.actions.preferredPartyType());
  }

  /**
   * Say what happens to a name the register does not have yet.
   *
   * One line, and only while that choice is the one showing. Most bilag are
   * from someone the company meets once, so the ordinary case is a name in the
   * field and nothing to read about it.
   */
  function showPartyNote(): void {
    const note = el<HTMLSpanElement>('#party-note');
    const isNew = ctx.partyInput.value.trim() !== '' && partyChoice() === null;
    note.textContent = isNew ? 'Ny motpart. Navnet lagres når du fører.' : '';
    note.hidden = !isNew;
  }

  /** Put a name in the box, and say which registered party it is, if one. */
  function setPartyText(text: string, party: Party | null): void {
    ctx.partyInput.value = text;
    ctx.pickedParty = party;
    closePartyList();
    showPartyNote();
  }

  /**
   * Refresh what depends on the register and the direction.
   *
   * Called wherever the list used to be rebuilt: the parties arrived, the
   * direction flipped, the form was reset. The list itself is drawn when it
   * opens, so only an open one needs drawing again.
   */
  function fillParties(): void {
    if (!ctx.partyList.hidden) openPartyList(ctx.partyInput.value);
    showPartyNote();
    ctx.actions.populateFilterParties();
  }

  /**
   * Show the registered parties matching `query`, the group the direction
   * implies on top.
   *
   * Both groups stay available: a refund from a supplier is money in, and a
   * credit note to a customer is money out, so filtering one away would make
   * ordinary corrections impossible to record properly.
   */
  function openPartyList(query: string): void {
    const matching = partiesMatching(query, ctx.parties);
    const groups: [string, Party[]][] = [
      ['Kunder', matching.filter((party) => party.party_type === 'kunde')],
      ['Leverandører', matching.filter((party) => party.party_type === 'leverandor')],
    ];
    if (currentDirection(ctx) !== 'inn') groups.reverse();

    ctx.partyList.replaceChildren();
    ctx.listed = [];
    ctx.active = -1;
    for (const [label, members] of groups) {
      if (members.length === 0) continue;
      const heading = document.createElement('li');
      heading.className = 'combo-group';
      heading.setAttribute('role', 'presentation');
      heading.textContent = label;
      ctx.partyList.append(heading);
      for (const party of members) {
        const row = document.createElement('li');
        row.id = `party-option-${party.id}`;
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        row.dataset.index = String(ctx.listed.length);
        const number = document.createElement('span');
        number.className = 'combo-number';
        number.textContent = party.party_id;
        row.append(number, party.name);
        ctx.partyList.append(row);
        ctx.listed.push(party);
      }
    }
    if (ctx.listed.length === 0) {
      const empty = document.createElement('li');
      empty.className = 'combo-empty';
      empty.setAttribute('role', 'presentation');
      // Ikke en feil: et navn ingen er registrert under, blir en ny motpart.
      empty.textContent =
        query.trim() === ''
          ? 'Ingen registrerte motparter ennå. Skriv navnet, så lagres det når du fører.'
          : 'Ingen registrerte motparter passer. Navnet lagres som ny motpart når du fører.';
      ctx.partyList.append(empty);
    }
    ctx.partyList.hidden = false;
    ctx.partyInput.setAttribute('aria-expanded', 'true');
    ctx.partyToggle.setAttribute('aria-expanded', 'true');
  }

  function closePartyList(): void {
    ctx.partyList.hidden = true;
    ctx.active = -1;
    ctx.partyInput.removeAttribute('aria-activedescendant');
    ctx.partyInput.setAttribute('aria-expanded', 'false');
    ctx.partyToggle.setAttribute('aria-expanded', 'false');
  }

  /** Move the keyboard's place in the open list, and keep it in view. */
  function moveActive(step: number): void {
    if (ctx.listed.length === 0) return;
    ctx.active = (ctx.active + step + ctx.listed.length) % ctx.listed.length;
    for (const row of ctx.partyList.querySelectorAll<HTMLElement>('[role="option"]')) {
      const isActive = row.dataset.index === String(ctx.active);
      row.setAttribute('aria-selected', String(isActive));
      if (isActive) {
        ctx.partyInput.setAttribute('aria-activedescendant', row.id);
        row.scrollIntoView({ block: 'nearest' });
      }
    }
  }

  /** The user chose a registered party: theirs now, not the bilag's. */
  function pickParty(party: Party): void {
    ctx.touched.add('party_id');
    ctx.actions.markField('party_id', null);
    setPartyText(party.name, party);
  }

  // Per keystroke rather than on change: the list narrows while the name is
  // being written, and a re-read that lands mid-word must already know the
  // field is the user's.
  ctx.partyInput.addEventListener('input', () => {
    ctx.touched.add('party_id');
    ctx.actions.markField('party_id', null);
    ctx.pickedParty = null;
    openPartyList(ctx.partyInput.value);
    showPartyNote();
  });

  ctx.partyInput.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (ctx.partyList.hidden) openPartyList('');
      moveActive(event.key === 'ArrowDown' ? 1 : -1);
    } else if (event.key === 'Enter' && !ctx.partyList.hidden && ctx.active >= 0) {
      // Picks the row, and does not submit the form.
      event.preventDefault();
      const party = ctx.listed[ctx.active];
      if (party !== undefined) pickParty(party);
    } else if (event.key === 'Escape' && !ctx.partyList.hidden) {
      event.preventDefault();
      closePartyList();
    }
  });

  ctx.partyInput.addEventListener('blur', closePartyList);

  // The arrow lists everyone, not just what matches the box: with a name
  // already in it, a filtered list would show that name and nothing to pick
  // instead, which is the one time the list is wanted.
  ctx.partyToggle.addEventListener('click', () => {
    if (ctx.partyList.hidden) {
      ctx.partyInput.focus();
      openPartyList('');
    } else {
      closePartyList();
    }
  });

  // Mousedown, not click, keeps the focus in the box, so its blur does not
  // close the list before the click lands.
  ctx.partyList.addEventListener('mousedown', (event) => event.preventDefault());
  ctx.partyToggle.addEventListener('mousedown', (event) => event.preventDefault());
  ctx.partyList.addEventListener('click', (event) => {
    const row = (event.target as HTMLElement).closest<HTMLElement>('[role="option"]');
    const party = row === null ? undefined : ctx.listed[Number(row.dataset.index)];
    if (party !== undefined) pickParty(party);
  });

  /**
   * The party the voucher points at, registering the name in the box first
   * when no registered party has it.
   *
   * Only the name goes in. The number is generated and the organisasjonsnummer
   * stays empty, because a name is what the bilag actually said, and a party
   * with nothing but a name is still a party the next bilag can be matched
   * against.
   */
  async function chosenParty(): Promise<number | null> {
    const registered = partyChoice();
    if (registered !== null) return registered.id;
    // The box, not the proposal: it is the one the user can correct.
    const name = ctx.partyInput.value.trim();
    if (name === '') return null;
    try {
      const party = await createParty(ctx.company.id, {
        // Money out means we are the customer, so the other side is a supplier.
        party_type: ctx.actions.movement() === 'ut' ? 'leverandor' : 'kunde',
        name,
      });
      ctx.parties = [...ctx.parties, party];
      return party.id;
    } catch (error: unknown) {
      // Said in terms of the form the user is looking at. The register's own
      // wording is about numbers and duplicates, which reads like a mystery
      // next to a payment that has nothing wrong with it.
      throw new ApiError(
        error instanceof ApiError ? error.status : 0,
        `Vi fikk ikke lagt ${name} inn som motpart, så betalingen er ikke ført. ` +
          'Velg «ingen valgt» og før den, eller prøv igjen.',
        null,
      );
    }
  }

  return {
    partyChoice,
    setPartyText,
    fillParties,
    showPartyNote,
    chosenParty,
  };
}
