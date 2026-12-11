/**
 * Pure presentation and workflow helpers for `/aksjonaer/` and Altinn 3
 * systembruker status on `/organisasjon/#altinn`.
 */

import type {
  AksjonaerYear,
  RegisterPrefill,
  RegisterRoleCandidate,
  Shareholder,
  ShareholderHolding,
  SystemUserStatus,
} from './api';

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

const KIND_LABELS: Record<'person' | 'selskap' | 'utenlandsk', string> = {
  person: 'Person',
  selskap: 'Selskap',
  utenlandsk: 'Utenlandsk',
};

export function shareholderKindLabel(kind: 'person' | 'selskap' | 'utenlandsk'): string {
  return KIND_LABELS[kind] ?? kind;
}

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

/** Status prose for the Altinn 3 systembruker section on `/organisasjon/#altinn`. */
export function systemUserSentence(status: SystemUserStatus): string {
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
  return (
    'For å sende aksjonærregisteroppgaven (RF-1086) direkte fra Myntos trenger selskapet en ' +
    'godkjent systembruker i Altinn. Du oppretter forespørselen her og godkjenner den en gang ' +
    'i Altinn.'
  );
}

/** Format an integer share count with Norwegian thousands spacing. */
export function formatShares(shares: number): string {
  return new Intl.NumberFormat('nb-NO', { maximumFractionDigits: 0 }).format(shares);
}

/** Format a decimal par value string with Norwegian spacing and exact decimals (2–6). */
export function formatParValue(value: string): string {
  const cleaned = value.trim().replace(',', '.');
  const num = Number(cleaned);
  if (!cleaned || Number.isNaN(num)) return `${value} kr`;
  const fracPart = cleaned.includes('.') ? cleaned.split('.')[1].replace(/0+$/, '') : '';
  const fracDigits = Math.min(6, Math.max(2, fracPart.length));
  return `${new Intl.NumberFormat('nb-NO', {
    minimumFractionDigits: fracDigits,
    maximumFractionDigits: fracDigits,
  }).format(num)} kr`;
}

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
