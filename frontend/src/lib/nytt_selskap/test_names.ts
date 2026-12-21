/**
 * Auto-generated Norwegian example company names for blank practice test
 * companies (`is_test = true`). Matches the backend's word pool so both the
 * live preview in `/nytt-selskap/` and API-generated names feel consistent.
 */

const PREFIXES = [
  'Nordlys',
  'Fjordblikk',
  'Vindmølle',
  'Solvik',
  'Kystlinje',
  'Granitt',
  'Birkelund',
  'Skogbryn',
  'Lynghei',
  'Fjelltopp',
  'Varde',
  'Havbris',
  'Snøfnugg',
  'Eikeli',
  'Tind',
  'Sjøsprøyt',
] as const;

export type TestOrgForm = 'AS' | 'ENK';

export function buildTestCompanyName(prefix: string, orgForm: TestOrgForm): string {
  return `${prefix} Test ${orgForm}`;
}

/** Return true if `value` matches one of our generated suggestions (either AS or ENK). */
export function isSuggestedTestName(value: string): boolean {
  const trimmed = value.trim();
  return PREFIXES.some(
    (prefix) =>
      trimmed === buildTestCompanyName(prefix, 'AS') ||
      trimmed === buildTestCompanyName(prefix, 'ENK'),
  );
}

/** Swap only the trailing AS/ENK suffix when the user still has an auto-suggested name. */
export function swapSuggestedOrgForm(current: string, orgForm: TestOrgForm): string | null {
  const trimmed = current.trim();
  for (const prefix of PREFIXES) {
    if (
      trimmed === buildTestCompanyName(prefix, 'AS') ||
      trimmed === buildTestCompanyName(prefix, 'ENK')
    ) {
      return buildTestCompanyName(prefix, orgForm);
    }
  }
  return null;
}

/**
 * Pick a fresh example company name that does not match `current` or any
 * existing company name on the user's account.
 */
export function nextTestCompanyName(
  orgForm: TestOrgForm,
  existingNames: readonly string[],
  current = '',
): string {
  const taken = new Set(
    [...existingNames, current].map((item) => item.trim().toLowerCase()).filter(Boolean),
  );
  const candidates = PREFIXES.map((prefix) => buildTestCompanyName(prefix, orgForm));
  const available = candidates.filter((name) => !taken.has(name.toLowerCase()));
  const pool = available.length > 0 ? available : candidates;
  const idx = Math.floor(Math.random() * pool.length);
  return pool[idx] ?? buildTestCompanyName(PREFIXES[0], orgForm);
}
