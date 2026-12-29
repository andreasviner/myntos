/**
 * Pure presentation and workflow helpers for `/aksjonaer/` and Altinn 3
 * systembruker status on `/organisasjon/#altinn`.
 */

import type {
  AksjonaerYear,
  BookedDividendHint,
  RegisterPrefill,
  RegisterRoleCandidate,
  ShareClassYear,
  ShareEvent,
  Shareholder,
  ShareholderHolding,
  SystemUserStatus,
} from './api';
import { parseNorwegianAmount } from './number_parse';

export type SubmissionStep =
  | 'read_only'
  | 'not_configured'
  | 'blocked'
  | 'needs_systembruker'
  | 'ready';

const EVENT_TYPE_LABELS: Record<string, string> = {
  stiftelse: 'Stiftelse',
  nyemisjon: 'Nyemisjon',
  overdragelse: 'Overdragelse (kjøp/salg/arv/gave)',
  utbytte: 'Utbytte',
  splitt: 'Aksjesplitt',
  spleis: 'Aksjespleis',
  fondsemisjon: 'Fondsemisjon',
  kapitalforhoyelse_palydende: 'Kapitalforhøyelse (økt pålydende)',
  kapitalnedsettelse: 'Kapitalnedsettelse',
  likvidasjon: 'Likvidasjon / sletting av aksjer',
  fusjon_tilgang: 'Skattefri fusjon (tilgang / overtakende)',
  fisjon_tilgang: 'Skattefri fisjon (tilgang / overtakende)',
  fusjon_avgang: 'Skattefri fusjon / trekantfusjon (avgang)',
  fisjon_avgang: 'Skattefri fisjon med sletting (avgang)',
  utfisjonering_palydende: 'Skattefri utfisjonering (redusert pålydende)',
  klasseendring: 'Sammenslåing/deling/korrigering av aksjeklasse',
  tilbakebetaling_kapital: 'Tilbakebetaling av innbetalt kapital (Post 22)',
};

export function eventTypeLabel(eventType: string): string {
  return EVENT_TYPE_LABELS[eventType] ?? eventType;
}

export function filingStatusLabel(status: 'sendt' | 'bekreftet' | 'feilet'): string {
  if (status === 'bekreftet') return 'Bekreftet mottatt av Skatteetaten';
  if (status === 'feilet') return 'Feilet under innsending';
  return 'Sendt (ikke bekreftet)';
}

/** Readable identifier for tables; never exposes unmasked personal national IDs. */
export function shareholderIdentifier(
  holder: Pick<
    Shareholder | ShareholderHolding,
    'kind' | 'national_id_masked' | 'orgnr' | 'foreign_id' | 'country_code'
  >,
): string {
  if (holder.kind === 'person') {
    return holder.national_id_masked ?? 'Mangler fødselsnummer';
  }
  if (holder.kind === 'selskap') {
    if (!holder.orgnr) return 'Mangler org.nr.';
    const d = holder.orgnr.replace(/\s+/g, '');
    return d.length === 9 ? `${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6)}` : holder.orgnr;
  }
  if (holder.foreign_id) return `${holder.foreign_id} (${holder.country_code})`;
  return `Utenlandsk (${holder.country_code})`;
}

/** Decide what stands in the way of submitting RF-1086 for the chosen year. */
export function submissionStep(
  data: Pick<AksjonaerYear, 'blocked' | 'submission_available' | 'systembruker_approved'>,
  canWrite: boolean,
): SubmissionStep {
  if (!canWrite) return 'read_only';
  if (data.blocked) return 'blocked';
  if (!data.submission_available) return 'not_configured';
  if (!data.systembruker_approved) return 'needs_systembruker';
  return 'ready';
}

/** Explicit confirmation checkbox text shown before irreversible RF-1086 submission. */
export function confirmSentence(params: {
  companyName: string;
  orgnr: string;
  year: number;
  shareClassName: string;
  shareholderCount: number;
}): string {
  const { companyName, orgnr, year, shareClassName, shareholderCount } = params;
  const form = shareholderCount === 1 ? '1 underskjema' : `${shareholderCount} underskjemaer`;
  return (
    `Jeg bekrefter at aksjonærregisteroppgaven (RF-1086) for ${companyName} (org.nr. ${orgnr}) ` +
    `for inntektsåret ${year} (${shareClassName}, hovedskjema og ${form}) er kontrollert og skal ` +
    'sendes til Skatteetaten.'
  );
}

export const RF1086_RESOURCE = 'ske-innrapportering-aksjonaerregisteroppgave';

/** Status prose for the Altinn 3 systembruker section on `/organisasjon/#altinn`. */
export function systemUserSentence(
  status: SystemUserStatus,
  options?: { companyVerified?: boolean },
): string {
  if (!status.available) {
    return (
      'Altinn-systembruker er ikke satt opp i denne installasjonen ennå. Kontakt drift eller sjekk ' +
      'Maskinporten- og Altinn-oppsettet.'
    );
  }
  if (status.approved && status.system_user) {
    const labels = status.system_user.resources
      .map((res) => status.resource_labels[res] ?? res)
      .join(', ');
    return `Tilkoblingen til Altinn er godkjent. Myntos kan sende på vegne av selskapet for: ${labels}.`;
  }
  if (status.system_user) {
    const st = status.system_user.status;
    if (st === 'new') {
      return (
        'Det finnes en ventende forespørsel om systembruker i Altinn. Åpne lenken under for å ' +
        'godkjenne Myntos i Altinn, og trykk deretter «Sjekk status i Altinn».'
      );
    }
    return (
      `Forrige forespørsel om systembruker har status «${st}» i Altinn. Opprett en ny forespørsel ` +
      'hvis du vil koble selskapet til Altinn.'
    );
  }
  if (options?.companyVerified === false) {
    return (
      'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger ' +
      'selskapet en godkjent systembruker i Altinn. Godkjenningen i Altinn bekrefter samtidig ' +
      'selskapet i Myntos, uten separat ID-porten-samtykke.'
    );
  }
  return (
    'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger ' +
    'selskapet en godkjent systembruker i Altinn. Du oppretter forespørselen her og godkjenner ' +
    'den en gang i Altinn.'
  );
}

/** Recommended resource ids for the «Alle anbefalte» preset in «Avansert». */
export function recommendedSystemUserResources(
  status: Pick<SystemUserStatus, 'default_resources' | 'resource_labels'>,
): string[] {
  const known = Object.keys(status.resource_labels);
  const defaults = Array.isArray(status.default_resources) ? status.default_resources : [];
  if (defaults.length === 0) return known;
  if (known.length === 0) return [...defaults];
  const knownSet = new Set(known);
  const valid = defaults.filter((res) => knownSet.has(res));
  return valid.length > 0 ? valid : known;
}

/** Resources that should start checked inside the collapsed «Avansert» picker. */
export function initialSelectedSystemUserResources(
  status: Pick<SystemUserStatus, 'approved' | 'system_user' | 'default_resources' | 'resource_labels'>,
): string[] {
  if (status.approved && status.system_user && status.system_user.resources.length > 0) {
    return [...status.system_user.resources];
  }
  return recommendedSystemUserResources(status);
}

/** Resource list for the «Kun aksjonærregisteroppgaven (RF-1086)» preset. */
export function rf1086OnlyResources(
  status: Pick<SystemUserStatus, 'default_resources' | 'resource_labels'>,
): string[] {
  if (Object.prototype.hasOwnProperty.call(status.resource_labels, RF1086_RESOURCE)) {
    return [RF1086_RESOURCE];
  }
  const fallback = recommendedSystemUserResources(status);
  return fallback.length > 0 ? [fallback[0]] : [RF1086_RESOURCE];
}

/**
 * Normalize checked resources in `resource_labels` order and decide whether an
 * explicit `resources` override needs to be sent to the backend.
 *
 * Returns `null` when nothing is checked (caller must block submission),
 * `undefined` when the selection matches `default_resources` verbatim (so the
 * default request omits the override), or the ordered array of selected ids.
 */
export function resolveSelectedResources(
  checked: readonly string[],
  status: Pick<SystemUserStatus, 'default_resources' | 'resource_labels'>,
): string[] | undefined | null {
  const picked = new Set(checked.filter((res) => res.trim() !== ''));
  if (picked.size === 0) return null;

  const ordered: string[] = [];
  for (const key of Object.keys(status.resource_labels)) {
    if (picked.has(key)) {
      ordered.push(key);
      picked.delete(key);
    }
  }
  for (const extra of picked) ordered.push(extra);

  const defaults = recommendedSystemUserResources(status);
  if (
    defaults.length === ordered.length &&
    defaults.every((res) => ordered.includes(res))
  ) {
    return undefined;
  }
  return ordered;
}

/** Format an integer share count with Norwegian thousands spacing. */
export function formatShares(shares: number): string {
  return new Intl.NumberFormat('nb-NO', { maximumFractionDigits: 0 }).format(shares);
}

/** Format a decimal par value string with Norwegian spacing and exact decimals (2–6), without floats. */
export function formatParValue(value: string): string {
  const cleaned =
    parseNorwegianAmount(value, { decimals: 6, allowThousandsDot: false }) ??
    value.trim().replace(',', '.');
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return `${value} kr`;
  const intRaw = match[2].replace(/^0+(?=\d)/, '');
  const fracRaw = (match[3] ?? '').replace(/0+$/, '');
  const hasNonZero = /[1-9]/.test(intRaw) || /[1-9]/.test(fracRaw);
  const sign = match[1] === '-' && hasNonZero ? '-' : '';
  const intFormatted = intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0');
  const fracDigits = Math.min(6, Math.max(2, fracRaw.length));
  const fracFormatted = fracRaw.slice(0, fracDigits).padEnd(fracDigits, '0');
  return `${sign}${intFormatted},${fracFormatted} kr`;
}

/** Exact BigInt round-half-up ownership percentage formatted with Norwegian decimal comma ("33,33"). */
export function formatOwnershipPercent(shares: number, totalShares: number): string {
  if (!Number.isFinite(shares) || !Number.isFinite(totalShares) || totalShares <= 0 || shares <= 0) {
    return '0,00';
  }
  const s = BigInt(Math.trunc(shares));
  const total = BigInt(Math.trunc(totalShares));
  if (s <= 0n || total <= 0n) return '0,00';
  const bps = (s * 10000n * 2n + total) / (2n * total);
  return `${bps / 100n},${String(bps % 100n).padStart(2, '0')}`;
}

/** Exact BigInt øre equality check across decimal strings ("30000" === "30000.00"). */
export function equalMoneyStrings(a: string | null | undefined, b: string | null | undefined): boolean {
  const aOre = parseMoneyOre(a);
  const bOre = parseMoneyOre(b);
  return aOre !== null && bOre !== null && aOre === bOre;
}

/** Exact BigInt øre sum of decimal strings formatted to 2 decimals ("1234.50"). */
export function addMoneyOre(a: bigint, raw: string | null | undefined): bigint {
  return a + (parseMoneyOre(raw) ?? 0n);
}

/** Format BigInt øre into a canonical 2-decimal API/display string ("1234.50"). */
export { formatOreDecimal };

function normalizeCandidateName(name: string): string {
  return name
    .normalize('NFC')
    .toLocaleLowerCase('nb-NO')
    .replace(/[-.]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Filter Brønnøysund board/management candidates down to those not already
 * recorded as shareholders in the company's aksjeeierbok.
 */
export function unmatchedRoleCandidates(
  candidates: readonly RegisterRoleCandidate[],
  shareholders: readonly Pick<Shareholder, 'name' | 'orgnr'>[],
): RegisterRoleCandidate[] {
  const existingNames = new Set(shareholders.map((h) => normalizeCandidateName(h.name)));
  const existingOrgnrs = new Set(
    shareholders
      .map((h) => (h.orgnr ? h.orgnr.replace(/\s+/g, '') : ''))
      .filter((v) => v.length === 9),
  );
  return candidates.filter((cand) => {
    if (cand.orgnr && existingOrgnrs.has(cand.orgnr.replace(/\s+/g, ''))) return false;
    return !existingNames.has(normalizeCandidateName(cand.name));
  });
}

export interface RegisterClassOpeningPrefill {
  openingYear: string;
  openingShares: string;
  openingParValue: string;
  openingShareCapital: string;
  openingPaidInCapital: string;
  openingPaidInPremium: string;
}

/**
 * Derive opening values for «Ny aksjeklasse» from Brønnøysundregistrene.
 *
 * Returns null for companies founded during ``year`` (opening balance 01.01
 * must be 0 under RF-1086; capital belongs on the Stiftelse event instead) or
 * when Brreg lacks exact NOK share capital / share count.
 */
export function registerClassPrefill(
  prefill: RegisterPrefill | null,
  year: number,
): RegisterClassOpeningPrefill | null {
  if (!prefill || prefill.newly_founded_in_year) return null;
  const estYear = establishedYearFrom(prefill.established_on);
  if (estYear !== null && estYear >= year) return null;
  if (
    prefill.currency !== 'NOK' ||
    !prefill.share_capital ||
    !prefill.shares ||
    prefill.shares <= 0 ||
    !prefill.par_value ||
    !prefill.par_value_exact
  ) {
    return null;
  }
  return {
    openingYear: String(year - 1),
    openingShares: String(prefill.shares),
    openingParValue: prefill.par_value,
    openingShareCapital: prefill.share_capital,
    openingPaidInCapital: prefill.share_capital,
    openingPaidInPremium: '0.00',
  };
}

export interface RegisterStiftelsePrefill {
  eventDate: string;
  totalShares: string;
  parValueAfter: string;
  totalAmount: string;
}

export interface SkatteetatenPrefillState {
  disabled: boolean;
  reason: string | null;
}

/**
 * Parse the 4-digit founding year from an ISO date string ("YYYY-MM-DD"), or null.
 */
export function establishedYearFrom(establishedOn: string | null | undefined): number | null {
  if (!establishedOn) return null;
  const match = /^(\d{4})/.exec(establishedOn.trim());
  if (!match) return null;
  const parsed = Number(match[1]);
  return Number.isInteger(parsed) && parsed >= 1900 && parsed <= 2100 ? parsed : null;
}

/**
 * Determine whether Skatteetaten's prior-year RF-1086 prefill button should be
 * disabled and why.
 *
 * Companies founded in ``year`` (or after ``year``) have no RF-1086 for
 * ``year - 1`` at Skatteetaten. If the user already tried fetching for ``year``
 * and Skatteetaten answered 409 ``aksjonaer_prefill_not_found``, disable the
 * button for that year as well so it stops feeling like a dead button.
 */
export function skatteetatenPrefillState(params: {
  year: number;
  registerPrefill: Pick<RegisterPrefill, 'established_on' | 'newly_founded_in_year'> | null;
  notFoundForYear?: boolean;
}): SkatteetatenPrefillState {
  const { year, registerPrefill, notFoundForYear = false } = params;
  const estYear = establishedYearFrom(registerPrefill?.established_on);

  if (estYear !== null && estYear > year) {
    return {
      disabled: true,
      reason: `Ikke tilgjengelig – selskapet ble stiftet i ${estYear}.`,
    };
  }
  if (registerPrefill?.newly_founded_in_year || (estYear !== null && estYear === year)) {
    return {
      disabled: true,
      reason: `Ikke tilgjengelig – selskapet ble stiftet i ${year} og har ingen tidligere oppgave hos Skatteetaten.`,
    };
  }
  if (notFoundForYear) {
    return {
      disabled: true,
      reason: `Skatteetaten har ingen tidligere aksjonærregisteroppgave å hente for ${year}.`,
    };
  }
  return { disabled: false, reason: null };
}

/**
 * Format concise Norwegian fact chips from Brønnøysundregistrene so users see
 * exactly what was fetched (capital, shares, par value, founding date).
 */
export function registerPrefillFacts(
  prefill: Pick<
    RegisterPrefill,
    'share_capital' | 'currency' | 'shares' | 'par_value' | 'par_value_exact' | 'established_on'
  > | null,
  formatMoney: (value: string) => string,
  formatDate: (iso: string) => string,
): string[] {
  if (!prefill) return [];
  const facts: string[] = [];
  if (prefill.share_capital) {
    facts.push(
      prefill.currency && prefill.currency !== 'NOK'
        ? `Aksjekapital ${prefill.share_capital} ${prefill.currency}`
        : `Aksjekapital ${formatMoney(prefill.share_capital)}`,
    );
  }
  if (prefill.shares && prefill.shares > 0) {
    facts.push(`${formatShares(prefill.shares)} aksjer`);
  }
  if (prefill.par_value) {
    const parTxt = `Pålydende ${formatParValue(prefill.par_value)}`;
    facts.push(prefill.par_value_exact ? parTxt : `${parTxt} (snitt)`);
  }
  if (prefill.established_on) {
    facts.push(`Stiftet ${formatDate(prefill.established_on)}`);
  }
  return facts;
}

/**
 * Derive Stiftelse event defaults for a newly founded AS from Brønnøysundregistrene.
 */
export function registerStiftelsePrefill(
  prefill: RegisterPrefill | null,
  year: number,
): RegisterStiftelsePrefill | null {
  if (!prefill || !prefill.newly_founded_in_year) return null;
  const eventDate = prefill.established_on ?? `${year}-01-15`;
  const hasCapital = prefill.currency === 'NOK' && Boolean(prefill.share_capital);
  return {
    eventDate,
    totalShares: prefill.shares && prefill.shares > 0 ? String(prefill.shares) : '',
    parValueAfter: hasCapital && prefill.par_value ? prefill.par_value : '',
    totalAmount: hasCapital && prefill.share_capital ? prefill.share_capital : '',
  };
}

/** True when cached Brønnøysund data is missing or predates capital/role capture. */
export function needsRegisterRefresh(prefill: RegisterPrefill | null): boolean {
  if (prefill === null) return true;
  return prefill.share_capital === null && prefill.role_candidates.length === 0;
}

/** True when the company is an AS/ASA eligible for RF-1086 auto-setup. */
export function isSupportedOrgForm(
  data: Pick<AksjonaerYear, 'organisation_form' | 'findings'>,
): boolean {
  if (data.findings.some((f) => f.code === 'organisasjonsform_ikke_stottet')) return false;
  const form = (data.organisation_form ?? '').trim().toUpperCase();
  return form === '' || form === 'AS' || form === 'ASA';
}

export type AutoFetchAction =
  | { kind: 'fetch_register'; createShareClass: boolean }
  | { kind: 'import_skatteetaten' }
  | { kind: 'create_class_from_register' }
  | { kind: 'none' };

/**
 * Decide which automatic prefill fetch (if any) `/aksjonaer/` should trigger on
 * load so users do not have to press manual Brønnøysund / Skatteetaten buttons.
 *
 * Never overwrites existing shareholders or events, never resurrects a share
 * class the user just deleted, and never auto-initialises non-AS entities.
 */
export function nextAutoFetchStep(params: {
  data: Pick<
    AksjonaerYear,
    | 'year'
    | 'organisation_form'
    | 'submission_available'
    | 'systembruker_approved'
    | 'classes'
    | 'shareholders'
    | 'events'
    | 'findings'
    | 'register_prefill'
  >;
  canWrite: boolean;
  alreadyFetchedRegister: boolean;
  alreadyTriedSkatteetaten: boolean;
  alreadyAutoCreatedClass: boolean;
  userDeletedClass: boolean;
  notFoundForYear: boolean;
}): AutoFetchAction {
  const {
    data,
    canWrite,
    alreadyFetchedRegister,
    alreadyTriedSkatteetaten,
    alreadyAutoCreatedClass,
    userDeletedClass,
    notFoundForYear,
  } = params;

  if (!canWrite || !isSupportedOrgForm(data)) return { kind: 'none' };

  const registerEmpty =
    data.classes.length === 0 && data.shareholders.length === 0 && data.events.length === 0;
  const noHoldersOrEvents = data.shareholders.length === 0 && data.events.length === 0;
  const canAutoCreateClass = registerEmpty && !userDeletedClass && !alreadyAutoCreatedClass;

  const skatteState = skatteetatenPrefillState({
    year: data.year,
    registerPrefill: data.register_prefill,
    notFoundForYear,
  });
  const skatteEligible =
    data.submission_available &&
    data.systembruker_approved &&
    noHoldersOrEvents &&
    !alreadyTriedSkatteetaten &&
    !skatteState.disabled;

  if (needsRegisterRefresh(data.register_prefill) && !alreadyFetchedRegister) {
    // When Skatteetaten prefill will not run, combine Brreg lookup and class creation
    // into one call; otherwise fetch Brreg first so established_on gates Skatteetaten.
    return { kind: 'fetch_register', createShareClass: !skatteEligible && canAutoCreateClass };
  }

  if (skatteEligible) {
    return { kind: 'import_skatteetaten' };
  }

  if (
    canAutoCreateClass &&
    data.register_prefill !== null &&
    (data.register_prefill.share_capital !== null || data.register_prefill.established_on !== null)
  ) {
    return { kind: 'create_class_from_register' };
  }

  return { kind: 'none' };
}

function parseMoneyOre(
  value: string | null | undefined,
  allowThousandsDot = false,
): bigint | null {
  if (!value) return null;
  const cleaned = parseNorwegianAmount(value, { decimals: 6, allowThousandsDot });
  if (cleaned === null) return null;
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return null;
  const sign = match[1] === '-' ? -1n : 1n;
  const whole = BigInt(match[2]);
  const fracRaw = match[3] ?? '';
  const frac2 = BigInt((fracRaw + '00').slice(0, 2));
  const thirdDigit = fracRaw.length > 2 ? Number(fracRaw[2]) : 0;
  const roundUp = thirdDigit >= 5 ? 1n : 0n;
  return sign * (whole * 100n + frac2 + roundUp);
}

function formatOreDecimal(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const frac = String(abs % 100n).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${frac}`;
}

/**
 * Filter resolved `/laan/` dividends for the year that have not yet been
 * recorded as an `utbytte` event in `/aksjonaer/`.
 */
export function unmatchedBookedDividends(
  dividends: readonly BookedDividendHint[],
  events: readonly Pick<ShareEvent, 'event_type' | 'event_date' | 'total_amount'>[],
): BookedDividendHint[] {
  const recorded = events.filter((ev) => ev.event_type === 'utbytte');
  return dividends.filter((div) => {
    const divOre = parseMoneyOre(div.total_amount);
    return !recorded.some((ev) => {
      if (ev.event_date !== div.decision_date) return false;
      const evOre = parseMoneyOre(ev.total_amount);
      return divOre !== null && evOre !== null && divOre === evOre;
    });
  });
}

/** Split an integer share count as evenly as possible across `count` lines. */
export function allocateSharesEvenly(totalShares: number, count: number): number[] {
  if (count <= 0) return [];
  const safeTotal = Math.max(0, Math.trunc(totalShares));
  const base = Math.floor(safeTotal / count);
  let rem = safeTotal - base * count;
  const out: number[] = [];
  for (let i = 0; i < count; i += 1) {
    out.push(base + (rem > 0 ? 1 : 0));
    if (rem > 0) rem -= 1;
  }
  return out;
}

/**
 * Compute `shares * parValue` with exact integer arithmetic (no IEEE-754 float
 * drift), rounded half-up to 2 decimal places (`"15000.00"`).
 */
export function computeExactLineAmount(shares: number, parValue: string): string {
  if (!Number.isSafeInteger(shares) || shares <= 0) return '';
  const cleaned = parseNorwegianAmount(parValue, { decimals: 6, allowThousandsDot: false });
  if (cleaned === null) return '';
  const match = /^(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return '';
  const frac = match[2] ?? '';
  const scale = BigInt(10) ** BigInt(frac.length);
  const parScaled = BigInt(match[1]) * scale + BigInt(frac || '0');
  const numerator = BigInt(shares) * parScaled * 100n;
  const half = scale / 2n;
  const ore = (numerator + half) / scale;
  return formatOreDecimal(ore);
}

/**
 * Distribute a decimal NOK amount proportionally across positive weights using
 * exact integer-øre largest-remainder rounding so the parts always sum exactly
 * to `totalAmount`.
 */
export function allocateProportionalMoney(
  totalAmount: string,
  weights: readonly number[],
  options?: { allowThousandsDot?: boolean },
): string[] {
  if (weights.length === 0) return [];
  const totalOre = parseMoneyOre(totalAmount, options?.allowThousandsDot ?? true);
  if (totalOre === null || totalOre <= 0n) return weights.map(() => '0.00');
  const safeWeights = weights.map((w) => (Number.isFinite(w) && w > 0 ? BigInt(Math.trunc(w)) : 0n));
  const weightSum = safeWeights.reduce((acc, w) => acc + w, 0n);
  if (weightSum <= 0n) return weights.map(() => '0.00');

  const floors: bigint[] = [];
  const remainders: Array<{ index: number; rem: bigint }> = [];
  let allocated = 0n;
  for (let i = 0; i < safeWeights.length; i += 1) {
    const num = totalOre * safeWeights[i];
    const fl = num / weightSum;
    floors.push(fl);
    allocated += fl;
    remainders.push({ index: i, rem: num % weightSum });
  }
  let left = totalOre - allocated;
  remainders.sort((a, b) => (b.rem > a.rem ? 1 : b.rem < a.rem ? -1 : a.index - b.index));
  for (let i = 0; i < remainders.length && left > 0n; i += 1) {
    if (safeWeights[remainders[i].index] === 0n) continue;
    floors[remainders[i].index] += 1n;
    left -= 1n;
  }
  return floors.map(formatOreDecimal);
}

/**
 * Unassigned opening shares remaining on a share class, used to pre-fill the
 * opening-shares field when adding a shareholder to an existing company.
 */
export function remainingOpeningShares(
  sc: Pick<ShareClassYear, 'id' | 'opening_shares'> &
    Partial<Pick<ShareClassYear, 'opening' | 'shareholders'>>,
  shareholders: readonly Pick<Shareholder, 'id' | 'opening_holdings'>[],
  excludeHolderId?: number,
): number {
  const key = String(sc.id);
  let assigned = 0;
  for (const holder of shareholders) {
    if (excludeHolderId !== undefined && holder.id === excludeHolderId) continue;
    assigned += holder.opening_holdings[key] ?? 0;
  }
  if (sc.shareholders) {
    let computedAssigned = 0;
    for (const h of sc.shareholders) {
      if (excludeHolderId !== undefined && h.shareholder_id === excludeHolderId) continue;
      computedAssigned += h.opening_shares;
    }
    assigned = Math.max(assigned, computedAssigned);
  }
  const target = sc.opening ? sc.opening.shares : sc.opening_shares;
  return Math.max(0, target - assigned);
}

/**
 * Which pending-request action button carries primary (green) emphasis on
 * `/organisasjon/#altinn`:
 * - `'approve'`: «Godkjenn i Altinn ↗» is primary, «Sjekk status i Altinn» is ghost.
 * - `'check'`: «Sjekk status i Altinn» is primary, «Godkjenn i Altinn ↗» is ghost
 *   (after opening Altinn or returning from another tab, because confirming status
 *   is the next step).
 */
export type SystemUserPendingFocus = 'approve' | 'check';

export type SystemUserCheckTrigger = 'manual' | 'return' | 'load';

export interface SystemUserCheckOutcome {
  focus: SystemUserPendingFocus;
  statusMessage: string | null;
  statusTone: 'ok' | 'error';
}

/** True when a company has an open Altinn systembruker request waiting for approval. */
export function isSystemUserPending(status: SystemUserStatus | null): boolean {
  return Boolean(
    status &&
      status.available &&
      !status.approved &&
      status.system_user !== null &&
      status.system_user.status === 'new',
  );
}

/**
 * Decide button emphasis and status feedback after polling Altinn for a pending
 * systembruker request (`POST .../altinn/systembruker/oppdater`).
 *
 * - `'return'` (returning from another tab/window): keeps «Sjekk status i Altinn»
 *   primary when Altinn has not recorded approval yet, with a short hint so the
 *   user can press it again once Altinn updates.
 * - `'manual'` (user pressed «Sjekk status i Altinn»): if still unapproved, resets
 *   emphasis back to `'approve'` («Godkjenn i Altinn ↗» primary again) so the user
 *   is pointed back to Altinn with a clear notice.
 * - `'load'` (automatic check when `/organisasjon/` opens, e.g. Altinn's redirect):
 *   updates silently to approved if done, otherwise stays quiet.
 */
export function resolveSystemUserCheck(params: {
  answer: SystemUserStatus;
  trigger: SystemUserCheckTrigger;
  previousFocus: SystemUserPendingFocus;
}): SystemUserCheckOutcome {
  const { answer, trigger, previousFocus } = params;
  if (answer.approved) {
    return {
      focus: 'approve',
      statusMessage:
        trigger === 'load'
          ? null
          : 'Systembrukeren er godkjent i Altinn. Selskapet kan nå sende oppgaver direkte fra Myntos.',
      statusTone: 'ok',
    };
  }
  if (trigger === 'load') {
    return { focus: previousFocus, statusMessage: null, statusTone: 'error' };
  }
  if (trigger === 'return') {
    if (!isSystemUserPending(answer)) {
      return {
        focus: 'approve',
        statusMessage: 'Status er oppdatert fra Altinn, men forespørselen ble ikke godkjent.',
        statusTone: 'error',
      };
    }
    return {
      focus: 'check',
      statusMessage:
        'Ikke oppdatert i Altinn ennå. Trykk «Sjekk status i Altinn» når du har godkjent, eller åpne lenken på nytt.',
      statusTone: 'error',
    };
  }
  // Manual click while unapproved: flip back to original emphasis so «Godkjenn i Altinn ↗»
  // is clearly the primary action again.
  return {
    focus: 'approve',
    statusMessage:
      previousFocus === 'check'
        ? 'Ikke godkjent i Altinn ennå. Åpne «Godkjenn i Altinn» for å fullføre godkjenningen.'
        : 'Status er oppdatert, men forespørselen er ikke godkjent i Altinn ennå.',
    statusTone: 'error',
  };
}
