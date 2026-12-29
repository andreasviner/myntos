/**
 * Confirming a company through Altinn, and the question asked first when
 * somebody else already has.
 *
 * More than one set of books may be confirmed for an orgnr, but never without
 * the person being told (docs/ARCHITECTURE.md § Confirmed ownership): two
 * confirmed sets can both file for the company. The backend refuses the first
 * attempt with `company_already_claimed`, and only a second one carrying the
 * person's yes goes through. Both pages that confirm come through here, so
 * «Nytt selskap» and «Selskapet» cannot ask the question differently, or
 * forget to.
 */

import {
  ALREADY_CLAIMED,
  ApiError,
  verifyCompany,
  type AuthorizedParty,
  type Company,
} from './api';
import { el } from './dom';

const ALTINN_URN_PREFIX =
  /^urn:altinn:(?:accesspackage|rolecode|external-role:ccr|role):/i;

const MAX_ACCESS_LABELS = 3;

/**
 * Enhetsregisteret / organizational roles, ordered by human relevance.
 * Altinn 3 returns both 4-letter codes (DAGL, INNH) and slugs (daglig-leder,
 * innehaver) alongside ~25 derived Altinn 2 role codes and ~130 derived access
 * packages for an owner; showing just the registered role(s) answers "why is
 * this company in my list?" without flooding the picker.
 */
const PRIMARY_ROLES: readonly (readonly [label: string, codes: readonly string[]])[] = [
  ['Daglig leder', ['dagl', 'daglig-leder']],
  ['Styrets leder', ['lede', 'styrets-leder', 'styreleder']],
  ['Innehaver', ['innh', 'innehaver']],
  ['Nestleder', ['nest', 'nestleder']],
  ['Styremedlem', ['medl', 'styremedlem']],
  ['Varamedlem', ['vara', 'varamedlem']],
  ['Regnskapsfører', ['regn', 'regnskapsforer']],
  ['Revisor', ['revi', 'revisor']],
  ['Deltaker', ['dtpr', 'dtso', 'deltaker-delt-ansvar', 'deltaker-fullt-ansvar']],
  ['Komplementær', ['komp', 'komplementar']],
  ['Forretningsfører', ['ffor', 'forretningsforer']],
  ['Kontaktperson', ['kont', 'kontaktperson', 'kontaktperson-nuf']],
  ['Norsk representant', ['repr', 'norsk-representant-for-utenlandsk-enhet']],
  ['Bestyrende reder', ['best', 'bestyrende-reder']],
  ['Bostyrer', ['bobu', 'bostyrer']],
  ['Signatur', ['sign', 'signatur', 'signaturrett', 'signatur-i-fellesskap', 'signatur-hver-for-seg']],
  ['Prokura', ['prok', 'prokura', 'prokura-i-fellesskap', 'prokura-hver-for-seg']],
];

/**
 * High-level Altinn 3 access packages (and legacy `hadm`) that summarize broad
 * authority when no registered organizational role is present (for example
 * after Altinn 2 roles stop being returned, or for delegated client packages).
 */
const HEADLINE_ACCESS_PACKAGES: readonly (readonly [label: string, codes: readonly string[]])[] = [
  ['Regnskapsfører med signeringsrettighet', ['regnskapsforer-med-signeringsrettighet']],
  ['Regnskapsfører uten signeringsrettighet', ['regnskapsforer-uten-signeringsrettighet']],
  ['Regnskapsfører lønn', ['regnskapsforer-lonn']],
  ['Ansvarlig revisor', ['ansvarlig-revisor']],
  ['Revisormedarbeider', ['revisormedarbeider']],
  ['Forretningsfører', ['forretningsforer-eiendom']],
  ['Hovedadministrator', ['hovedadministrator']],
];

/** Accounting-relevant Altinn 3 access packages, shown first when no headline role applies. */
const ACCOUNTING_ACCESS_PACKAGES: readonly (readonly [code: string, label: string])[] = [
  ['merverdiavgift', 'Merverdiavgift'],
  ['skatt-naering', 'Skatt næring'],
  ['regnskap-okonomi-rapport', 'Regnskap og økonomi'],
  ['lonn', 'Lønn'],
  ['a-ordning', 'A-ordning'],
  ['aksjer-og-eierforhold', 'Aksjer og eierforhold'],
  ['krav-og-utlegg', 'Krav og utlegg'],
  ['skattegrunnlag', 'Skattegrunnlag'],
  ['saeravgifter', 'Særavgifter'],
  ['tilgangsstyrer', 'Tilgangsstyrer'],
  ['klientadministrator', 'Klientadministrator'],
];

/** Delegated legacy Altinn 2 role codes, used only when no ER role or access package exists. */
const DELEGATED_ROLES: readonly (readonly [code: string, label: string])[] = [
  ['regna', 'Regnskapsmedarbeider'],
  ['loper', 'Lønn og personalmedarbeider'],
  ['signe', 'Begrenset signeringsrettighet'],
  ['utinn', 'Utfyller/innsender'],
  ['kladm', 'Klientadministrator'],
  ['admai', 'Altinn-administrator'],
  ['apiadm', 'API-administrator'],
  ['attst', 'Attestering'],
];

function normalizeAltinnCode(value: string): string {
  return value.trim().replace(ALTINN_URN_PREFIX, '').trim();
}

function collectUniqueCodes(items: readonly string[] | undefined): Map<string, string> {
  const byKey = new Map<string, string>();
  for (const raw of items ?? []) {
    const code = normalizeAltinnCode(raw);
    if (code === '') continue;
    const key = code.toLowerCase();
    if (!byKey.has(key)) byKey.set(key, code);
  }
  return byKey;
}

function matchOrderedGroups(
  codes: ReadonlyMap<string, string>,
  groups: readonly (readonly [label: string, keys: readonly string[]])[],
): string[] {
  const matched: string[] = [];
  for (const [label, keys] of groups) {
    if (keys.some((key) => codes.has(key))) {
      matched.push(label);
    }
  }
  return matched;
}

function summarizeList(items: readonly string[], total = items.length): string {
  if (items.length === 0) return '';
  const visible = items.slice(0, MAX_ACCESS_LABELS);
  const remaining = total - visible.length;
  return remaining > 0 ? `${visible.join(', ')} + ${remaining} til` : visible.join(', ');
}

function summarizePrioritized(
  codes: ReadonlyMap<string, string>,
  known: readonly (readonly [code: string, label: string])[],
): string {
  const prioritized: string[] = [];
  const consumed = new Set<string>();
  for (const [code, label] of known) {
    if (codes.has(code)) {
      prioritized.push(label);
      consumed.add(code);
    }
  }
  for (const [key, raw] of codes) {
    if (!consumed.has(key)) prioritized.push(raw);
  }
  return summarizeList(prioritized);
}

/**
 * Format a concise human-readable summary of why Altinn offers a company in
 * the picker on `/nytt-selskap/`.
 *
 * In production Altinn expands an owner's role (e.g. `innehaver` or
 * `daglig-leder`) into ~25 derived Altinn 2 role codes and 130+ Altinn 3
 * access packages. Rather than dumping every code, this picks the highest
 * signal tier:
 *
 * 1. Registered organizational roles (`Innehaver`, `Daglig leder`, `Styrets leder`…)
 * 2. Headline Altinn 3 access packages (accountant/auditor packages, `Hovedadministrator`)
 * 3. Up to three delegated access packages (accounting-relevant first, `+ N til`)
 * 4. Up to three delegated legacy roles (`Regnskapsmedarbeider`…, `+ N til`)
 */
export function formatPartyAccess(
  party: Pick<AuthorizedParty, 'roles' | 'access_packages'>,
): string {
  const roles = collectUniqueCodes(party.roles);
  const packages = collectUniqueCodes(party.access_packages);

  const primaryRoles = matchOrderedGroups(roles, PRIMARY_ROLES);
  if (primaryRoles.length > 0) return summarizeList(primaryRoles);

  const headlinePackages = matchOrderedGroups(packages, HEADLINE_ACCESS_PACKAGES);
  if (headlinePackages.length > 0) return summarizeList(headlinePackages);

  if (roles.has('hadm')) return 'Hovedadministrator';

  if (packages.size > 0) {
    return summarizePrioritized(packages, ACCOUNTING_ACCESS_PACKAGES);
  }

  if (roles.size > 0) {
    return summarizePrioritized(roles, DELEGATED_ROLES);
  }

  return '';
}

/** Put the question to the person; true means «Ja». */
export type AskAnyway = (name: string) => Promise<boolean>;

/**
 * The window in `components/ClaimedDialog.astro`, which every page that
 * confirms carries.
 *
 * Escape and «Avbryt» both close it without a yes, so anything but the «Ja»
 * button is a no.
 */
export function askClaimedAnyway(name: string): Promise<boolean> {
  const dialog = el<HTMLDialogElement>('#likevel-dialog');
  // Fail closed if already open (e.g. concurrent Altinn tab-return check)
  // rather than throwing InvalidStateError from showModal().
  if (dialog.open) return Promise.resolve(false);
  const nameEl = el('#likevel-navn', dialog);
  nameEl.dataset.noTranslate = 'true';
  nameEl.textContent = name;
  return new Promise((resolve) => {
    dialog.returnValue = '';
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ja'), { once: true });
    dialog.showModal();
  });
}

/**
 * Confirm `company`, asking first when another account has confirmed its orgnr.
 *
 * Resolves with the confirmed company, or null when the person answered
 * «Avbryt»: the books stay unconfirmed, which is a choice and not a failure.
 * `agreed` is for a page that asked already, where the company was picked, so
 * the same question is not put twice. Every other refusal is thrown as it came.
 */
export async function confirmOwnership(
  company: Company,
  { agreed = false, ask = askClaimedAnyway }: { agreed?: boolean; ask?: AskAnyway } = {},
): Promise<Company | null> {
  if (agreed) return verifyCompany(company.id, true);
  try {
    return await verifyCompany(company.id);
  } catch (error: unknown) {
    if (!(error instanceof ApiError && error.code === ALREADY_CLAIMED)) throw error;
  }
  if (!(await ask(company.name))) return null;
  return verifyCompany(company.id, true);
}
