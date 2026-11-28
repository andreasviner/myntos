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

const ACCESS_PACKAGE_URN_PREFIX = 'urn:altinn:accesspackage:';

function normalizeAccessPackage(value: string): string {
  const trimmed = value.trim();
  if (trimmed.startsWith(ACCESS_PACKAGE_URN_PREFIX)) {
    return trimmed.slice(ACCESS_PACKAGE_URN_PREFIX.length);
  }
  return trimmed;
}

/**
 * Format Altinn's own authorization codes for a party row: legacy roles,
 * Altinn 3 access packages (tilgangspakker), or both.
 *
 * From 2026-12-01 Altinn roles stop counting in access checks and
 * tilgangspakker replace them, so a party may arrive with `access_packages`
 * and an empty `roles` list. Deduplicates across both lists (including URN vs
 * short-slug forms) so transition overlap never repeats the same code.
 */
export function formatPartyAccess(
  party: Pick<AuthorizedParty, 'roles' | 'access_packages'>,
): string {
  const seen = new Set<string>();
  const unique = (
    items: readonly string[] | undefined,
    normalize: (value: string) => string,
  ): string[] => {
    const out: string[] = [];
    for (const raw of items ?? []) {
      const value = normalize(raw);
      if (value === '' || seen.has(value)) continue;
      seen.add(value);
      out.push(value);
    }
    return out;
  };
  const roles = unique(party.roles, (value) => value.trim());
  const packages = unique(party.access_packages, normalizeAccessPackage);
  return [roles.join(', '), packages.join(', ')].filter(Boolean).join(' · ');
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
  el('#likevel-navn', dialog).textContent = name;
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
