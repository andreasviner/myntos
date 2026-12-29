/**
 * Step 1 helpers for `/nytt-selskap/`: Enhetsregisteret lookup and Altinn
 * authorized-party picker. Split out of `nytt-selskap.astro` to keep the
 * Astro page modular and maintainable.
 */

import {
  ApiError,
  getGovernmentLoginStatus,
  governmentLoginStartUrl,
  listAuthorizedParties,
  lookupUnit,
  type AuthorizedParty,
  type Company,
  type Membership,
  type RegisteredUnit,
} from '../api';
import { el, setStatus, show } from '../dom';
import { orgnummer } from '../format';
import { t } from '../i18n';
import { askClaimedAnyway, formatPartyAccess } from '../ownership';
import { standing } from '../register';
import { canInCompany, setActiveCompany } from '../session';

export const digitsOf = (value: string): string => value.replace(/[^0-9]+/g, '');

/** Choose the landing route for an existing company based on its backend permissions. */
export function existingCompanyEntryPath(company: Company): string {
  if (canInCompany(company, 'ledger:read')) return '/';
  if (canInCompany(company, 'invoices:read')) return '/faktura/';
  if (canInCompany(company, 'quotes:read')) return '/tilbud/';
  return '/timelister/';
}

/** What the register says about a unit, in one line under the orgnr field. */
export function describeRegisteredUnit(unit: RegisteredUnit): string {
  const parts = [unit.organisation_form_description, unit.city].filter(
    (part): part is string => typeof part === 'string' && part !== '',
  );
  if (!unit.registered_in_vat_register && !unit.deleted_on) {
    parts.push(t('ikke mva-registrert', 'not VAT registered'));
  }
  parts.push(...standing(unit));
  return parts.join(' · ');
}

export interface OrgnrLookupHandle {
  registered: () => RegisteredUnit | null;
  choose: (orgnr: string, name: string) => void;
}

/**
 * Fill in the company name from its organisasjonsnummer via Enhetsregisteret.
 * Advisory throughout: register downtime never blocks setting up books.
 */
export function wireOrgnrLookup(form: HTMLFormElement, settled: () => void): OrgnrLookupHandle {
  const orgnrField = el<HTMLInputElement>('input[name="orgnr"]', form);
  const nameField = el<HTMLInputElement>('input[name="name"]', form);
  const hint = el('#orgnr-hint');

  let found: RegisteredUnit | null = null;
  let pending: ReturnType<typeof setTimeout> | undefined;
  let latest = 0;
  let ourName: string | null = null;
  let ourNameOrgnr: string | null = null;

  const setName = (value: string, forOrgnr: string): void => {
    if (nameField.value.trim() === '' || nameField.value === ourName) {
      nameField.value = value;
      ourName = value;
      ourNameOrgnr = forOrgnr;
    }
  };

  const clearStaleAutoName = (currentOrgnr: string): void => {
    if (ourName !== null && ourNameOrgnr !== currentOrgnr && nameField.value === ourName) {
      nameField.value = '';
      ourName = null;
      ourNameOrgnr = null;
    }
  };

  const lookup = (orgnr: string): void => {
    const ticket = ++latest;
    hint.textContent = t('Slår opp i Enhetsregisteret …', 'Looking up in the Brønnøysund Register …');
    void lookupUnit(orgnr)
      .then((unit) => {
        if (ticket !== latest) return;
        setName(unit.name, orgnr);
        found = unit;
        hint.textContent = describeRegisteredUnit(unit);
        settled();
      })
      .catch((error: unknown) => {
        if (ticket !== latest) return;
        found = null;
        clearStaleAutoName(orgnr);
        hint.textContent =
          error instanceof ApiError
            ? t(
                `${error.message} Du kan skrive navnet selv.`,
                `${error.message} You can enter the name yourself.`,
              )
            : t(
                'Vi fikk ikke slått opp nummeret. Du kan skrive navnet selv.',
                'We could not look up the number. You can enter the name yourself.',
              );
        settled();
      });
  };

  orgnrField.addEventListener('input', () => {
    clearTimeout(pending);
    // Invalidate any in-flight lookup immediately, including 9-digit -> 9-digit pastes,
    // so an older slower response can never overwrite the newly typed organisation number.
    latest += 1;
    const orgnr = digitsOf(orgnrField.value);
    if (found !== null && found.orgnr !== orgnr) {
      found = null;
    }
    clearStaleAutoName(orgnr);
    if (orgnr.length !== 9) {
      hint.textContent = t(
        'Vi henter navnet fra Enhetsregisteret.',
        'We fetch the name from Enhetsregisteret.',
      );
      return;
    }
    pending = setTimeout(() => lookup(orgnr), 250);
  });

  return {
    registered: () => found,
    choose: (orgnr: string, name: string) => {
      clearTimeout(pending);
      orgnrField.value = orgnr;
      found = null;
      // Explicit selection (Altinn picker or URL prefill) always replaces any previous
      // company's name so switching parties never leaves the prior company's name behind.
      nameField.value = name;
      ourName = name;
      ourNameOrgnr = orgnr;
      lookup(orgnr);
    },
  };
}

export interface AltinnMountOptions {
  choose: (orgnr: string, name: string) => void;
  getCompanies: () => Company[];
  getMembership: () => Membership;
  isCompanyMode: () => boolean;
  onAvailable: () => void;
  onPicked: (party: AuthorizedParty, agreedAnyway: boolean) => void;
}

/** Mount the Altinn authorized-parties picker in Step 1. */
export function mountAltinnPicker(options: AltinnMountOptions): void {
  const block = el<HTMLDivElement>('#altinn');
  const intro = el<HTMLParagraphElement>('#altinn-intro');
  const altinnStatus = el<HTMLParagraphElement>('#altinn-status');
  const loginLink = el<HTMLAnchorElement>('#altinn-login');
  const list = el<HTMLUListElement>('#altinn-parter');

  let parties: AuthorizedParty[] = [];

  const pick = (party: AuthorizedParty, agreed: boolean): void => {
    setStatus(altinnStatus, '');
    options.choose(party.orgnr, party.name);
    options.onPicked(party, agreed);
  };

  const selectParty = (party: AuthorizedParty): void => {
    if (party.claimed) {
      void askClaimedAnyway(party.name).then((yes) => {
        if (yes) pick(party, true);
      });
      return;
    }
    pick(party, false);
  };

  const openExisting = (company: Company, path: string): void => {
    setActiveCompany(company);
    window.location.href = path;
  };

  const buildTags = (items: { label: string; kind?: 'slettet' }[]): HTMLSpanElement | null => {
    if (items.length === 0) return null;
    const group = document.createElement('span');
    group.className = 'oppsett-part-tags';
    for (const entry of items) {
      const tag = document.createElement('span');
      tag.className =
        entry.kind === 'slettet'
          ? 'oppsett-part-tag oppsett-part-tag-slettet'
          : 'oppsett-part-tag';
      tag.textContent = entry.label;
      group.append(tag);
    }
    return group;
  };

  const drawParty = (
    party: AuthorizedParty,
    existing: Company | undefined,
    inOwnOrg: boolean,
  ): HTMLElement => {
    const deleted = party.is_deleted === true;

    const text = document.createElement('span');
    text.className = 'oppsett-part-tekst';

    const name = document.createElement('span');
    name.className = 'oppsett-part-navn';
    name.dataset.noTranslate = '';
    name.textContent = party.name;

    const meta = document.createElement('span');
    meta.className = 'oppsett-part-meta';
    const number = document.createElement('span');
    number.className = 'oppsett-part-orgnr';
    number.textContent = orgnummer(party.orgnr);
    meta.append(number);
    const rest = [
      party.unit_type,
      party.parent_orgnr === null
        ? null
        : t(
            `underenhet av ${orgnummer(party.parent_orgnr)}`,
            `sub-unit of ${orgnummer(party.parent_orgnr)}`,
          ),
    ].filter((part): part is string => typeof part === 'string' && part !== '');
    if (rest.length > 0) meta.append(` · ${rest.join(' · ')}`);

    text.append(name, meta);

    const accessLabel = formatPartyAccess(party);
    if (accessLabel !== '') {
      const roles = document.createElement('span');
      roles.className = 'oppsett-part-roller';
      roles.textContent = accessLabel;
      text.append(roles);
    }

    if (
      existing !== undefined &&
      existing.name.trim().toLowerCase() !== party.name.trim().toLowerCase()
    ) {
      const foundAs = document.createElement('span');
      foundAs.className = 'oppsett-part-funnet';
      foundAs.textContent = t(
        `Satt opp som «${existing.name}»`,
        `Set up as "${existing.name}"`,
      );
      text.append(foundAs);
    }

    if (existing !== undefined) {
      const row = document.createElement('div');
      row.className = deleted
        ? 'oppsett-part oppsett-part-eksisterende oppsett-part-slettet'
        : 'oppsett-part oppsett-part-eksisterende';
      row.append(text);

      const side = document.createElement('span');
      side.className = 'oppsett-part-side';

      const tags: { label: string; kind?: 'slettet' }[] = [];
      if (deleted) tags.push({ label: t('Slettet', 'Deleted'), kind: 'slettet' });
      tags.push({
        label: inOwnOrg
          ? t('Allerede satt opp', 'Already set up')
          : t('Allerede tilgang', 'Already have access'),
      });
      const tagGroup = buildTags(tags);
      if (tagGroup !== null) side.append(tagGroup);

      const actions = document.createElement('span');
      actions.className = 'oppsett-part-knapper';
      const hasBooks = canInCompany(existing, 'ledger:read');

      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'btn btn-ghost btn-small';
      openBtn.textContent = t('Åpne', 'Open');
      openBtn.addEventListener('click', () => {
        openExisting(existing, existingCompanyEntryPath(existing));
      });
      actions.append(openBtn);

      if (inOwnOrg) {
        if (hasBooks) {
          const settingsBtn = document.createElement('button');
          settingsBtn.type = 'button';
          settingsBtn.className = 'btn btn-ghost btn-small';
          settingsBtn.textContent = t('Innstillinger', 'Settings');
          settingsBtn.addEventListener('click', () => {
            openExisting(existing, '/organisasjon/');
          });
          actions.append(settingsBtn);
        }
      } else {
        const setupOwnBtn = document.createElement('button');
        setupOwnBtn.type = 'button';
        setupOwnBtn.className = 'btn btn-ghost btn-small';
        setupOwnBtn.textContent = t('Sett opp eget', 'Set up own');
        setupOwnBtn.addEventListener('click', () => selectParty(party));
        actions.append(setupOwnBtn);
      }

      side.append(actions);
      row.append(side);
      return row;
    }

    const button = document.createElement('button');
    button.type = 'button';
    button.className = deleted ? 'oppsett-part oppsett-part-slettet' : 'oppsett-part';
    button.append(text);

    const tags: { label: string; kind?: 'slettet' }[] = [];
    if (deleted) tags.push({ label: t('Slettet', 'Deleted'), kind: 'slettet' });
    if (party.claimed) {
      tags.push({ label: t('Registrert av en annen', 'Registered by someone else') });
    }
    const tagGroup = buildTags(tags);
    if (tagGroup !== null) button.append(tagGroup);

    button.addEventListener('click', () => selectParty(party));
    return button;
  };

  const draw = (): void => {
    list.replaceChildren();
    const ownByOrgnr = new Map<string, Company>();
    const otherByOrgnr = new Map<string, Company>();
    const orgId = options.getMembership().organization_id;
    for (const company of options.getCompanies()) {
      if (company.orgnr === null || company.is_test === true) continue;
      if (company.organization_id === orgId) {
        ownByOrgnr.set(company.orgnr, company);
      } else if (!otherByOrgnr.has(company.orgnr)) {
        otherByOrgnr.set(company.orgnr, company);
      }
    }
    const ordered = [...parties].sort(
      (a, b) => Number(a.is_deleted === true) - Number(b.is_deleted === true),
    );
    for (const party of ordered) {
      const own = ownByOrgnr.get(party.orgnr);
      const existing = own ?? otherByOrgnr.get(party.orgnr);
      const item = document.createElement('li');
      item.append(drawParty(party, existing, own !== undefined));
      list.append(item);
    }
    show(list, parties.length > 0);
  };

  const load = (): void => {
    setStatus(
      altinnStatus,
      t('Henter selskapene fra Altinn …', 'Fetching companies from Altinn …'),
      'ok',
    );
    void listAuthorizedParties()
      .then((found) => {
        parties = found;
        setStatus(
          altinnStatus,
          found.length === 0
            ? t(
                'Altinn har ingen selskaper registrert på deg. Du kan skrive inn nummeret selv.',
                'Altinn has no companies registered to you. You can enter the number yourself.',
              )
            : '',
          'ok',
        );
        draw();
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 409) {
          show(loginLink, true);
          setStatus(
            altinnStatus,
            t(
              'Innloggingen i ID-porten har gått ut. Logg inn på nytt.',
              'Your ID-porten sign-in has expired. Please sign in again.',
            ),
          );
          return;
        }
        setStatus(
          altinnStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke hentet selskapene fra Altinn. Du kan skrive inn nummeret selv.',
                'We could not fetch your companies from Altinn. You can enter the number yourself.',
              ),
        );
      });
  };

  void getGovernmentLoginStatus('bekreft')
    .then((state) => {
      if (!state.available) return;
      options.onAvailable();
      show(block, options.isCompanyMode());
      loginLink.href = governmentLoginStartUrl('/nytt-selskap/', 'bekreft');
      show(loginLink, !state.logged_in);
      if (!state.logged_in) return;
      intro.textContent = t(
        'Selskapene du har rettigheter for i Altinn. Velg ett, så fyller vi ut resten.',
        'The companies you have rights for in Altinn. Pick one and we will fill in the rest.',
      );
      el('#manuelt-tittel').textContent = t(
        'Eller skriv inn organisasjonsnummeret selv',
        'Or enter the organisation number yourself',
      );
      load();
    })
    .catch(() => undefined);
}
