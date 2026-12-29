/**
 * Pure presentation and DOM-rendering helpers extracted from `parter.astro`.
 *
 * Covers Brønnøysund register check badges, client-side party filtering, and
 * explicit private-consumer vs. business classification for customers without
 * an organisasjonsnummer (required from 1 January 2027 B2B invoice rules).
 */

import type { Party, RegisterCheckItem } from './api';
import { registerStatusBadge } from './avstemming';
import { t } from './i18n';

/** Map `Party.is_business` to the `<select id="party-is-business">` value. */
export function customerTypeSelectValue(isBusiness: boolean | null | undefined): '' | 'false' | 'true' {
  if (isBusiness === false) return 'false';
  if (isBusiness === true) return 'true';
  return '';
}

/** Parse `<select id="party-is-business">` into API `is_business` (`boolean | null`). */
export function parseCustomerTypeSelect(raw: string, hasOrgnr: boolean): boolean | null {
  if (hasOrgnr) return true;
  if (raw === 'false') return false;
  if (raw === 'true') return true;
  return null;
}

/** Optional short badge label for customer classification in the parties table. */
export function customerClassificationBadge(
  party: Pick<Party, 'party_type' | 'orgnr' | 'is_business'>,
): { label: string; title: string } | null {
  if (party.party_type !== 'kunde' || party.orgnr !== null) return null;
  if (party.is_business === false) {
    return {
      label: t('Privat', 'Private'),
      title: t(
        'Privatperson / forbruker (faktureres uten krav om org.nr.)',
        'Private consumer (invoiced without business org. no. requirement)',
      ),
    };
  }
  if (party.is_business === true) {
    return {
      label: t('Bedrift', 'Business'),
      title: t('Bedrift / næringsdrivende uten norsk org.nr.', 'Business customer without Norwegian org. no.'),
    };
  }
  return null;
}

/** Filter parties by search query and party type. */
export function filterParties(
  parties: readonly Party[],
  query: string,
  kind: string,
): Party[] {
  const q = query.trim().toLowerCase();
  return parties.filter((party) => {
    if (kind !== '' && party.party_type !== kind) return false;
    if (q !== '') {
      const hay =
        `${party.name} ${party.party_id} ${party.orgnr ?? ''} ${party.email ?? ''} ${party.city ?? ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

/** Render Brønnøysund register check badge, metadata, and warnings inside `container`. */
export function renderRegisterDetails(container: HTMLElement, result: RegisterCheckItem): void {
  container.replaceChildren();
  const badgeInfo = registerStatusBadge(result);
  const badge = document.createElement('span');
  badge.className = `reg-badge tone-${badgeInfo.tone}`;
  badge.textContent = badgeInfo.label;
  container.append(badge);

  if (result.registered_name !== null) {
    const meta = document.createElement('p');
    meta.className = 'reg-meta';
    const nameSpan = document.createElement('span');
    nameSpan.setAttribute('data-no-translate', '');
    nameSpan.textContent = result.registered_name;
    meta.append(nameSpan);
    const vatText =
      result.registered_in_vat_register === true
        ? t('Mva-registrert', 'VAT registered')
        : result.registered_in_vat_register === false
          ? t('Ikke i mva-registeret', 'Not in VAT register')
          : '';
    const extraParts = [result.organisation_form, vatText].filter(
      (part): part is string => part !== null && part !== '',
    );
    if (extraParts.length > 0) {
      meta.append(` / ${extraParts.join(' / ')}`);
    }
    container.append(meta);
  } else if (result.unavailable_message !== null) {
    const meta = document.createElement('p');
    meta.className = 'reg-meta';
    meta.textContent = result.unavailable_message;
    container.append(meta);
  }

  if (result.warnings.length > 0) {
    const ul = document.createElement('ul');
    ul.className = 'reg-warnings';
    for (const warning of result.warnings) {
      const li = document.createElement('li');
      if (warning.severity === 'hoy') li.className = 'warn-hoy';
      li.textContent = `${warning.title}: ${warning.message}`;
      ul.append(li);
    }
    container.append(ul);
  }
}
