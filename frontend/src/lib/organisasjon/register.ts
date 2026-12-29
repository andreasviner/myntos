/**
 * Enhetsregisteret snapshot display, board/role access matrix, and register refresh.
 */

import { ApiError, type Company, getCompanyRegister, refreshCompany, type RegisterAccess, type RegisteredRoleWithAccess } from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, orgnummer } from '../format';
import { canInCompany, isTestCompany } from '../session';
import { ROLES, field, type OrgContext } from './state';

export function createRegister(ctx: OrgContext) {
  // --- Fra Enhetsregisteret ------------------------------------------------------
  //
  // Everything the register holds about the company, fetched rather than typed.
  // Only a handful of it is stored: the fields an invoice or a filing repeats;
  // the rest is shown and thrown away, because it changes without telling us
  // and some of it is other people's personal data.

  const yesNo = (value: boolean): string => (value ? 'Ja' : 'Nei');

  /** One person, and every role the register has them in. */
  interface Rolleinnehaver {
    name: string;
    orgnr: string | null;
    roles: string[];
    notes: string[];
    /** Whether they can open the books, and how sure we are. */
    access: RegisterAccess;
    /** The organization role they hold, or would hold on accepting. */
    accessRole: string | null;
    /** The Myntos-side name, when it is spelled differently from the register's. */
    accessName: string | null;
    /** Where a pending invitation went. */
    accessEmail: string | null;
  }

  /**
   * The register's roles, one row per person rather than one per role.
   *
   * The register answers per role, so a daglig leder who also chairs the board
   * arrives twice and used to be listed twice: the same name on two rows, which
   * reads as two people until you look twice. Grouping is the whole difference:
   * the question the table answers is who is behind this company, and the answer
   * is a list of people who each hold something.
   *
   * Keyed on the name together with the orgnr, because a revisor and a
   * regnskapsfører are companies and it is the number that tells two of them
   * apart. First appearance decides the order, which is the register's own.
   */
  function byPerson(roles: RegisteredRoleWithAccess[]): Rolleinnehaver[] {
    const holders = new Map<string, Rolleinnehaver>();
    for (const role of roles) {
      const key = `${role.name}|${role.orgnr ?? ''}`;
      let holder = holders.get(key);
      if (holder === undefined) {
        // The access mark is resolved per person, so every row for one holder
        // carries the same one and the first is as good as the last.
        holder = {
          name: role.name,
          orgnr: role.orgnr,
          roles: [],
          notes: [],
          access: role.access,
          accessRole: role.access_role,
          accessName: role.access_name,
          accessEmail: role.access_email,
        };
        holders.set(key, holder);
      }
      // The rollegruppe in parentheses only where it says something the role
      // does not: «Styremedlem (Styre)» earns it, «Daglig leder» does not.
      const label =
        role.group === role.code
          ? role.description
          : `${role.description} (${role.group_description})`;
      if (!holder.roles.includes(label)) holder.roles.push(label);
      if (role.elected_by !== null && !holder.notes.includes(role.elected_by)) {
        holder.notes.push(role.elected_by);
      }
    }
    return [...holders.values()];
  }

  function showRegister(): void {
    const list = el<HTMLDListElement>('#register-felt');
    const rows = el<HTMLTableSectionElement>('#register-roller-rader');
    list.replaceChildren();
    rows.replaceChildren();
    show(el('#register-roller'), false);
    show(el('#register-mer'), ctx.state.register !== null);
    const emptyBox = el('#register-tomt');
    const emptyText = emptyBox.querySelector('p');
    if (emptyText !== null) {
      emptyText.textContent =
        ctx.state.selskap !== null && ctx.state.selskap.orgnr === null
          ? 'Privatperson uten organisasjonsnummer står ikke oppført i Enhetsregisteret.'
          : 'Ingenting hentet fra registeret ennå.';
    }
    show(emptyBox, ctx.state.register === null);
    if (ctx.state.register === null) return;

    const unit = ctx.state.register.unit;
    field(list, 'Navn i registeret', unit.name, { noTranslate: true });
    field(list, 'Organisasjonsform', unit.organisation_form_description);
    field(
      list,
      'Forretningsadresse',
      [unit.address_line, [unit.postal_code, unit.city].filter(Boolean).join(' ')]
        .filter((part) => part !== null && part !== '')
        .join(', ') || null,
      { noTranslate: true },
    );
    field(list, 'Kommune', unit.municipality, { noTranslate: true });
    field(
      list,
      'Postadresse',
      unit.postal_address_line === null
        ? null
        : [
            unit.postal_address_line,
            [unit.postal_address_postal_code, unit.postal_address_city].filter(Boolean).join(' '),
          ]
            .filter((part) => part !== '')
            .join(', '),
      { noTranslate: true },
    );
    field(
      list,
      'Næringskode',
      unit.industry_code === null
        ? null
        : `${unit.industry_code} ${unit.industry_description ?? ''}`.trim(),
    );
    for (const [code, description] of unit.secondary_industries) {
      field(list, 'Binæring', `${code} ${description}`);
    }
    field(list, 'Sektor', unit.sector_description);
    field(list, 'Nettsted', unit.website, { noTranslate: true });
    field(list, 'Telefon', unit.phone, { noTranslate: true });
    field(list, 'Mobil', unit.mobile, { noTranslate: true });
    field(list, 'E-post', unit.email, { noTranslate: true });
    field(list, 'Stiftet', unit.established_on === null ? null : isoDate(unit.established_on));
    field(
      list,
      'Registrert i Enhetsregisteret',
      unit.registered_on === null ? null : isoDate(unit.registered_on),
    );
    field(list, 'Registrert i Merverdiavgiftsregisteret', yesNo(unit.registered_in_vat_register));
    field(
      list,
      'Registrert i Merverdiavgiftsregisteret fra',
      unit.registered_in_vat_register_on === null ? null : isoDate(unit.registered_in_vat_register_on),
    );
    field(list, 'Registrert i Foretaksregisteret', yesNo(unit.registered_in_foretaksregisteret));
    field(list, 'Siste innsendte årsregnskap', unit.last_submitted_annual_accounts);
    field(
      list,
      'Ansatte',
      // Null is "ingen har meldt inn et tall", which is a different thing from
      // none, and saying 0 would be an opplysning registeret aldri ga.
      unit.employees === null ? 'Ikke oppgitt' : String(unit.employees),
    );
    field(
      list,
      'Aksjekapital',
      // kroner() already writes the currency, so only a capital registered in
      // something other than NOK needs the code spelled out.
      unit.capital === null
        ? null
        : (unit.capital.currency === 'NOK'
            ? kroner(unit.capital.amount)
            : `${unit.capital.amount} ${unit.capital.currency}`) +
          (unit.capital.shares === null ? '' : ` · ${unit.capital.shares} aksjer`),
    );
    field(list, 'Underenhet av', unit.parent_orgnr === null ? null : orgnummer(unit.parent_orgnr), {
      noTranslate: true,
    });
    field(list, 'Målform', unit.language);
    field(list, 'Tidligere navn', unit.former_names.join(', ') || null, { noTranslate: true });
    field(list, 'Vedtektsfestet formål', unit.purpose.join(' ') || null);
    field(list, 'Aktivitet', unit.activity.join(' ') || null);
    // Only when true. "Konkurs: Nei" on every company is noise; "Konkurs: Ja"
    // is the one line somebody needs to see.
    if (unit.deleted_on) field(list, 'Slettet fra Enhetsregisteret', isoDate(unit.deleted_on));
    if (unit.bankrupt) field(list, 'Konkurs', 'Ja');
    if (unit.under_liquidation) field(list, 'Under avvikling', 'Ja');
    if (unit.under_forced_liquidation) field(list, 'Under tvangsavvikling', 'Ja');

    for (const holder of byPerson(ctx.state.register.roles)) {
      const row = document.createElement('tr');

      const who = document.createElement('td');
      const name = document.createElement('span');
      name.className = 'org-roller-navn';
      name.dataset.noTranslate = 'true';
      name.textContent = holder.name;
      who.append(name);
      // Only a revisor or a regnskapsfører has one, and then it is what tells
      // two firms with near-identical names apart.
      if (holder.orgnr !== null) {
        const number = document.createElement('span');
        number.className = 'org-roller-orgnr';
        number.textContent = orgnummer(holder.orgnr);
        who.append(number);
      }

      const what = document.createElement('td');
      const badges = document.createElement('ul');
      badges.className = 'org-rollemerker';
      for (const role of holder.roles) {
        const item = document.createElement('li');
        item.textContent = role;
        badges.append(item);
      }
      what.append(badges);

      row.append(who, what, accessCell(holder));
      rows.append(row);
    }
    show(el('#register-roller'), ctx.state.register.roles.length > 0);
  }

  /**
   * How each access mark reads, and what the reader should take from it.
   *
   * Four states for a person and one for a firm. The wording carries the
   * certainty rather than the colour doing it alone: «har tilgang» and «har
   * trolig tilgang» are different claims, and somebody scanning the column
   * should not have to know the palette to tell them apart.
   */
  const ACCESS_WORDS: Record<RegisterAccess, string | null> = {
    bekreftet: 'Har tilgang',
    trolig: 'Har trolig tilgang',
    invitert: 'Invitert',
    ingen: 'Ingen tilgang',
    // A revisor or regnskapsfører firm. «Ingen tilgang» on one answers a
    // question nobody asked, so the cell stays empty.
    selskap: null,
  };

  /** Why the mark says what it says, in one line, on hover and for a reader. */
  const ACCESS_WHY: Record<RegisterAccess, string> = {
    bekreftet:
      'Navnet stemmer med en ID-porten-innlogging, altså med Folkeregisteret, samme kilde som registeret selv bruker.',
    trolig:
      'Navnet stemmer med navnet på en Myntos-konto, men ingen har vist gjennom ID-porten at det er samme person.',
    invitert: 'Invitasjonen er sendt, men ikke tatt imot ennå.',
    ingen: 'Ingen med tilgang til regnskapet går under dette navnet.',
    selskap: 'Et selskap, ikke en person med innlogging her.',
  };

  const roleWord = (role: string | null): string | null =>
    role === null ? null : (ROLES.find(([value]) => value === role)?.[1] ?? role);

  /**
   * The Merknad cell: what the register says about this person, and whether
   * they can open the books.
   *
   * The «Inviter» button is the point of putting the mark here at all. Seeing
   * that a board member has no access is only useful next to the one thing to
   * do about it, and the alternative was to read the name, scroll up, and
   * retype it into a form.
   */
  function accessCell(holder: Rolleinnehaver): HTMLTableCellElement {
    const td = document.createElement('td');
    const word = ACCESS_WORDS[holder.access];
    if (word !== null) {
      const mark = document.createElement('span');
      mark.className = `org-tilgang org-tilgang-${holder.access}`;
      mark.title = ACCESS_WHY[holder.access];
      mark.textContent = word;
      const role = roleWord(holder.accessRole);
      if (role !== null) {
        const suffix = document.createElement('span');
        suffix.className = 'org-tilgang-rolle';
        suffix.textContent = role;
        mark.append(' ', suffix);
      }
      td.append(mark);
    }

    // Which name was matched, when it is not the one on this row. An
    // administrator who knows their colleagues should be able to see the join
    // and disagree with it.
    const detail =
      holder.access === 'invitert'
        ? holder.accessEmail
        : holder.accessName !== null
          ? `som ${holder.accessName}`
          : null;
    if (detail !== null) {
      const note = document.createElement('span');
      note.className = 'org-tilgang-detalj';
      if (holder.access === 'invitert') note.dataset.noTranslate = 'true';
      note.textContent = detail;
      td.append(note);
    }

    for (const elected of holder.notes) {
      const note = document.createElement('span');
      note.className = 'org-tilgang-detalj';
      note.textContent = elected;
      td.append(note);
    }

    if (ctx.mayManage() && holder.access === 'ingen') {
      const invite = document.createElement('button');
      invite.type = 'button';
      invite.className = 'btn-link';
      invite.textContent = 'Inviter';
      invite.addEventListener('click', () => ctx.actions.openInvite(holder.name));
      td.append(invite);
    }
    return td;
  }

  /** Say how old the answer on screen is, and where it came from. */
  function showRegisterAge(): void {
    el('#register-synk').textContent =
      ctx.state.register === null ? '' : `Hentet ${isoDate(ctx.state.register.fetched_at.slice(0, 10))}`;
  }

  /**
   * Show what the register last said, without asking it again.
   *
   * This is the page-load path. The old one asked Brønnøysund on every single
   * visit, which spent a round trip on an answer that changes a few times a
   * year and made the panel go blank whenever somebody else's service was slow.
   * Now the answer is stored when it is fetched, and a visit reads it back.
   *
   * A company with nothing stored (set up while the register was down) gets
   * one quiet fetch, which then stores it for every visit after this one.
   */
  let registerLoadSeq = 0;

  async function loadStoredRegister(company: Company): Promise<void> {
    if (company.orgnr === null || isTestCompany(company) || !canInCompany(company, 'ledger:read')) {
      ctx.state.register = null;
      showRegister();
      showRegisterAge();
      return;
    }
    const seq = ++registerLoadSeq;
    try {
      const stored = await getCompanyRegister(company.id);
      if (seq !== registerLoadSeq || ctx.state.selskap?.id !== company.id) return;
      ctx.state.register = stored;
      showRegister();
      showRegisterAge();
      if (stored === null && ctx.mayAdmin()) await loadRegister(company, true);
    } catch {
      // Silent: the books do not depend on it, and the panel says plainly that
      // nothing has been fetched.
    }
  }

  /** Ask the register for a fresh answer, and say what it moved. */
  async function loadRegister(company: Company, quiet = false): Promise<void> {
    const seq = ++registerLoadSeq;
    const status = el<HTMLParagraphElement>('#register-status');
    if (!quiet) setStatus(status, 'Henter fra Enhetsregisteret …', 'ok');
    await refreshCompany(company.id)
      .then((answer) => {
        ctx.state.companies = ctx.state.companies.map((item) => (item.id === answer.company.id ? answer.company : item));
        if (seq !== registerLoadSeq || ctx.state.selskap?.id !== answer.company.id) return;
        ctx.state.register = answer;
        ctx.state.selskap = answer.company;
        ctx.actions.showSelskap();
        showRegister();
        showRegisterAge();
        setStatus(
          status,
          answer.changed.length === 0
            ? 'Alt stemmer med registeret.'
            : `Oppdatert fra registeret: ${answer.changed.map(feltnavn).join(', ')}.`,
          'ok',
        );
      })
      .catch((error: unknown) => {
        // What is on screen stays on screen. It came from the register too,
        // just earlier, and «Hentet 12. mars» beside it says as much, which is
        // a better answer than blanking the panel because Brønnøysund is busy.
        // Quiet on the automatic pass: the register is a convenience, and a
        // banner about it on page load would sit on top of a page that works.
        if (quiet || seq !== registerLoadSeq || ctx.state.selskap?.id !== company.id) return;
        setStatus(
          status,
          error instanceof ApiError ? error.message : 'Vi fikk ikke kontakt med Enhetsregisteret.',
        );
      });
  }

  /** The stored fields, in the words the card above uses for them. */
  function feltnavn(name: string): string {
    const names: Record<string, string> = {
      address_line: 'adresse',
      postal_code: 'postnummer',
      city: 'sted',
      organisation_form: 'organisasjonsform',
      vat_registered: 'mva-registrering',
      vat_registered_from: 'mva-registrert fra',
      in_foretaksregisteret: 'Foretaksregisteret',
      industry_code: 'næringskode',
      industry_description: 'næring',
      website: 'nettsted',
      phone: 'telefon',
      email: 'e-post',
      parent_orgnr: 'hovedenhet',
    };
    return names[name] ?? name;
  }

  function wireRegister(): void {
    const button = el<HTMLButtonElement>('#register-hent');
    button.addEventListener('click', () => {
      const company = ctx.state.selskap;
      if (button.disabled || company === null || !ctx.mayAdmin() || company.orgnr === null || isTestCompany(company)) {
        return;
      }
      button.disabled = true;
      void loadRegister(company).finally(() => {
        button.disabled = false;
      });
    });
  }

  return {
    showRegister,
    showRegisterAge,
    loadStoredRegister,
    wireRegister,
  };
}
