/**
 * Pure presentation and payload helpers extracted from `massefakturering.astro`.
 *
 * Handles private vs. business customer classification in mass invoicing
 * (required from 1 January 2027 so clubs, landlords, and associations can
 * invoice private members without org.nr. cleanly) plus inkasso summary rendering.
 */

import type {
  CustomerGroup,
  CustomerGroupMember,
  InkassoExportBundle,
  MassInvoiceResult,
} from './api_portal';
import { kroner } from './format';
import { t } from './i18n';
import { summarizeInkassoCases } from './portal';

/** Parse `<select id="mass-buyer-is-business">` into `boolean | null`. */
export function parseMassBuyerTypeSelect(raw: string): boolean | null {
  if (raw === 'false') return false;
  if (raw === 'true') return true;
  return null;
}

/** Short suffix shown next to a customer group member without an org.nr. */
export function formatMemberClassificationSuffix(
  member: Pick<CustomerGroupMember, 'orgnr' | 'is_business'>,
): string {
  if (member.orgnr) return '';
  if (member.is_business === false) return t(' · Privat', ' · Private');
  if (member.is_business === true) return t(' · Bedrift', ' · Business');
  return t(' · Uten org.nr.', ' · No org. no.');
}

/**
 * Inspect the selected group's members without an org.nr. and return an
 * actionable hint when any of them are unclassified (so users can pick
 * "Privatperson" before creating drafts).
 */
export function describeMassGroupBuyerStatus(
  group: CustomerGroup | undefined,
  selectedOverride: boolean | null,
): string {
  if (!group || group.members.length === 0) return '';
  const withoutOrgnr = group.members.filter((m) => !m.orgnr);
  if (withoutOrgnr.length === 0) return '';
  const privateCount = withoutOrgnr.filter((m) => m.is_business === false).length;
  const unsetCount = withoutOrgnr.filter((m) => m.is_business == null).length;

  if (unsetCount > 0 && selectedOverride === null) {
    return t(
      `${unsetCount} kunde(r) i gruppen mangler org.nr. og kundetype. Velg «Privatperson / forbruker» over hvis de er privatkunder (f.eks. medlemmer eller leietakere), ellers merkes utkastene som bedrift.`,
      `${unsetCount} customer(s) in this group lack an org. no. and customer type. Choose "Private consumer" above if they are private individuals (e.g. members or tenants), otherwise drafts default to business.`,
    );
  }
  if (unsetCount > 0 && selectedOverride === false) {
    return t(
      `${unsetCount} kunde(r) uten org.nr. og kundetype faktureres som privatperson (og ${privateCount} er allerede merket privat).`,
      `${unsetCount} customer(s) without an org. no. and customer type will be invoiced as private consumers (${privateCount} already marked private).`,
    );
  }
  if (privateCount > 0) {
    return t(
      `${privateCount} kunde(r) i gruppen er merket som privatperson og faktureres uten krav om org.nr.`,
      `${privateCount} customer(s) in this group are marked as private consumers and will be invoiced without an org. no. requirement.`,
    );
  }
  return '';
}

/** Format the confirmation banner text after creating mass invoice drafts. */
export function formatMassInvoiceResultMessage(res: MassInvoiceResult): string {
  const privateCount = res.drafts.filter((d) => d.buyer_is_business === false).length;
  if (privateCount > 0) {
    return t(
      `Opprettet ${res.draft_count} fakturautkast for «${res.group_name}» (${privateCount} som privatperson, samlet ${kroner(res.total_gross)}).`,
      `Created ${res.draft_count} invoice drafts for "${res.group_name}" (${privateCount} as private consumer, total ${kroner(res.total_gross)}).`,
    );
  }
  return t(
    `Opprettet ${res.draft_count} fakturautkast for «${res.group_name}» (samlet ${kroner(res.total_gross)}).`,
    `Created ${res.draft_count} invoice drafts for "${res.group_name}" (total ${kroner(res.total_gross)}).`,
  );
}

/** Render the inkasso summary KPI tiles and table rows into the provided DOM nodes. */
export function renderInkassoBundleIntoDom(
  bundle: InkassoExportBundle,
  summaryEl: HTMLElement,
  tbody: HTMLElement,
): void {
  const stats = summarizeInkassoCases(bundle.cases);
  summaryEl.replaceChildren();
  const tiles: [string, string][] = [
    [t('Forfalte saker', 'Overdue cases'), String(stats.totalCases)],
    [t('Klare for inkasso', 'Ready for collection'), String(stats.readyCount)],
    [t('Rest hovedstol', 'Remaining principal'), kroner(bundle.total_principal)],
    [t('Totalt krav', 'Total claim'), kroner(bundle.total_claim)],
  ];
  for (const [label, value] of tiles) {
    const tile = document.createElement('div');
    tile.className = 'summary-tile';
    const lbl = document.createElement('span');
    lbl.className = 'summary-label';
    lbl.textContent = label;
    const val = document.createElement('span');
    val.className = 'summary-val';
    val.textContent = value;
    tile.append(lbl, val);
    summaryEl.append(tile);
  }

  tbody.replaceChildren();
  for (const c of bundle.cases) {
    const tr = document.createElement('tr');
    const tdNo = document.createElement('td');
    tdNo.textContent = c.document_number;
    const tdDebtor = document.createElement('td');
    tdDebtor.textContent = c.debtor_name;
    if (c.debtor_orgnr) {
      const sub = document.createElement('span');
      sub.className = 'cell-sub';
      sub.textContent = t(`Org.nr. ${c.debtor_orgnr}`, `Org. no. ${c.debtor_orgnr}`);
      tdDebtor.append(sub);
    }
    const tdPrincipal = document.createElement('td');
    tdPrincipal.className = 'num';
    tdPrincipal.textContent = kroner(c.remaining_principal);
    const tdExtras = document.createElement('td');
    tdExtras.className = 'num';
    const extrasSum =
      Number(c.booked_fees) + Number(c.booked_interest) + Number(c.accrued_unbilled_interest);
    tdExtras.textContent = kroner(extrasSum.toFixed(2));
    const tdClaim = document.createElement('td');
    tdClaim.className = 'num';
    tdClaim.textContent = kroner(c.total_claim_amount);
    const tdReady = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'row-badge';
    badge.dataset.tone = c.ready_for_inkasso ? 'ok' : 'warn';
    badge.textContent = c.ready_for_inkasso ? t('Klar', 'Ready') : t('Ikke klar', 'Not ready');
    tdReady.append(badge);
    if (c.warnings.length > 0) {
      const warn = document.createElement('span');
      warn.className = 'cell-sub';
      warn.textContent = c.warnings[0] ?? '';
      tdReady.append(warn);
    }
    tr.append(tdNo, tdDebtor, tdPrincipal, tdExtras, tdClaim, tdReady);
    tbody.append(tr);
  }
}
