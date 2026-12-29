/**
 * Zero-PII detection of untranslated or half-translated Norwegian prose in
 * English UI mode.
 *
 * Used in two places:
 * 1. Inside `translateText()` to reject greedy prefix regex matches whose
 *    output still contains Norwegian grammatical prose (preventing mixed
 *    English/Norwegian sentences like "Share class 01 har ingen aksjonærer").
 * 2. Inside `translateTextNode()` to report untranslated system alerts,
 *    findings, and status messages to `POST /api/v1/klientfeil` (respecting
 *    the company's `data_sharing` opt-in, sending only page + slot name).
 */

export type SystemAlertSlot = 'findings' | 'violations' | 'status' | 'alert' | 'errors';

// Unambiguous Norwegian grammatical clauses that never appear in idiomatic English.
const NORWEGIAN_CLAUSE_RE =
  /\b(?:har ingen|finner ikke|finnes ikke|kan ikke|er ikke|skal ikke|må ikke|bør ikke|blir ikke|ble ikke|var ikke|går ikke|tar ikke|gir ikke|stemmer ikke|tilhører ikke|hører ikke|passer ikke|støtter ikke|tillater ikke|bruker ikke|godtar ikke|overføres ikke|regner ikke|trenger ikke|vet ikke|må være|må oppgis|må velges|må legges|må sendes|må føres|må rettes|må bekrefte|må inneholde|må ha|kan bare|skal være|skal føres|skal sendes|er allerede|er avsluttet|er lukket|er låst|er deaktivert|er ugyldig|er utløpt|er oppløst|er slettet|er for lang|er for stor|er lengre enn|er tidligere enn|er større enn|er mindre enn|er ikke i|avviker fra|krever minst|mangler kontonummer|i kontoplanen|før innsending|ved innsending|under årsavslutning|under kontoplan|under periodelås|under anlegg|fra enhetsregisteret|av regnskapsåret|for regnskapsåret|et avsluttet år|et åpent år|i regnskapet|i filen|i registeret|av linjene|i stedet for|hvis du|når du|før du|som ikke er|som ikke finnes|går ikke i null|hører ikke hjemme|kan ikke brukes|kan ikke bokføres|kan ikke reverseres|kan ikke endres|er ikke åpnet|er ikke ført|er ikke satt opp|er ikke registrert|er ikke publisert|er ikke kontrollert|er ikke gjort opp|er ikke med i|har saldo|men ingen|i næringsspesifikasjonen)\b/i;

const QUOTED_SPAN_RE =
  /«[^»]{1,120}»|(?<![A-Za-zÆØÅæøå])'[^']{1,120}'(?![A-Za-zÆØÅæøå])|"[^"]{1,120}"/g;
const WORD_RE = /[A-Za-zÆØÅæøå]+(?:-[A-Za-zÆØÅæøå]+)*/g;

const NORWEGIAN_WORDS = new Set([
  'ikke',
  'eller',
  'etter',
  'før',
  'og',
  'som',
  'med',
  'fra',
  'på',
  'må',
  'skal',
  'blir',
  'ble',
  'være',
  'vært',
  'finnes',
  'finner',
  'mangler',
  'ugyldig',
  'utløpt',
  'avsluttet',
  'lukket',
  'låst',
  'deaktivert',
  'føres',
  'bokføres',
  'sendes',
  'opprettes',
  'rettes',
  'slettes',
  'velg',
  'oppgi',
  'gjenåpne',
  'regnskapsåret',
  'regnskapet',
  'kontoplanen',
  'bilaget',
  'bilagene',
  'selskapet',
  'aksjonærer',
  'aksjonær',
  'aksjeklasse',
  'årsregnskapet',
  'skattemeldingen',
  'næringsspesifikasjonen',
  'avskrivninger',
  'avskrivning',
  'egenkapitalen',
  'balansen',
  'linjen',
  'linjene',
  'filen',
  'filene',
  'perioden',
  'terminen',
  'datoen',
  'beløpet',
  'saldoen',
  'kontoen',
  'kontoene',
  'kunden',
  'leverandøren',
  'mva-meldingen',
  'mva-kode',
  'mva-koder',
  'driftsmidler',
  'driftsmidlet',
  'anleggsregisteret',
  'takseringsreglene',
  'underskjema',
  'hovedskjema',
  'reskontroen',
  'inngående',
  'utgående',
  'differanse',
  'oppløsningsdatoen',
  'fastsettelsesdato',
  'revisjonsberetning',
]);

const ENGLISH_WORDS = new Set([
  'the',
  'is',
  'are',
  'was',
  'were',
  'not',
  'cannot',
  'must',
  'before',
  'after',
  'with',
  'without',
  'from',
  'account',
  'voucher',
  'company',
  'year',
  'period',
  'invoice',
  'return',
  'balance',
  'posted',
  'closed',
  'locked',
  'invalid',
  'missing',
  'required',
  'submit',
  'submission',
]);

/** Return true when `text` contains clear Norwegian prose or mixed NB/EN output. */
export function looksLikeUntranslatedNorwegian(text: string): boolean {
  const stripped = text.trim();
  if (stripped.length < 8) return false;
  if (NORWEGIAN_CLAUSE_RE.test(stripped)) return true;

  const unquoted = stripped.replace(QUOTED_SPAN_RE, ' ');
  const matches = unquoted.match(WORD_RE);
  if (!matches) return false;

  const uniqueWords = new Set(matches.map((w) => w.toLowerCase()));
  let nbHits = 0;
  let enHits = 0;
  for (const w of uniqueWords) {
    if (NORWEGIAN_WORDS.has(w)) nbHits += 1;
    if (ENGLISH_WORDS.has(w)) enHits += 1;
  }
  return nbHits >= 3 && nbHits > enHits;
}

/**
 * Identify whether `el` sits inside a system findings/errors/status container
 * (never user-entered content or AI chat output).
 */
export function detectSystemAlertSlot(el: Element | null): SystemAlertSlot | null {
  let cur: Element | null = el;
  let depth = 0;
  let matched: SystemAlertSlot | null = null;
  while (cur !== null) {
    if (
      cur.hasAttribute('data-no-translate') ||
      cur.hasAttribute('data-user-content') ||
      cur.classList.contains('ki-msg')
    ) {
      return null;
    }
    if (matched === null && depth < 6) {
      const id = cur.id;
      if (
        cur.classList.contains('findings-box') ||
        cur.classList.contains('findings-list') ||
        cur.classList.contains('findings') ||
        id === 'errors-box' ||
        id === 'notes-box'
      ) {
        matched = 'findings';
      } else if (cur.classList.contains('violations') || id === 'violations') {
        matched = 'violations';
      } else if (id === 'errors' || cur.classList.contains('errors')) {
        matched = 'errors';
      } else {
        const role = cur.getAttribute('role');
        if (role === 'alert') matched = 'alert';
        else if (role === 'status' || cur.classList.contains('status') || id.endsWith('-status')) {
          matched = 'status';
        }
      }
    }
    cur = cur.parentElement;
    depth += 1;
  }
  return matched;
}
