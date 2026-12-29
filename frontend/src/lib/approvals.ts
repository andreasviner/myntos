/**
 * What /godkjenning/ says about a request a key is waiting on.
 *
 * A key whose person chose «Spør meg først» does not write on its own: the
 * request is stored, and the person approves or declines it here
 * (docs/agents-and-api.md rule 13). The same for an AI assistant and for a
 * program somebody wrote against the API, because a key is a key and the page
 * cannot tell them apart, nor should it need to.
 *
 * Most of this is translation of what the API returns into words a person
 * reads correctly, which is why it lives here and is tested: a request shown
 * as harmless when it posts a voucher is a person approving something blind.
 */

import type { Approval, ApprovalState, IdPortenPurpose } from './api';

/** How a request stands, in a few words. */
const STATE_LABELS: Record<ApprovalState, string> = {
  pending: 'Venter på godkjenning',
  running: 'Kjøres nå',
  done: 'Utført',
  failed: 'Avvist av Myntos',
  declined: 'Avvist',
  withdrawn: 'Trukket tilbake av agenten',
  expired: 'Gikk ut uten svar',
  key_stopped: 'Nøkkelen er stoppet',
};

export function approvalStateLabel(state: ApprovalState): string {
  return STATE_LABELS[state];
}

/** Whether a person still has something to decide. */
export function isWaiting(approval: Pick<Approval, 'status'>): boolean {
  return approval.status === 'pending';
}

/**
 * The heading of a request: who wants to do what.
 *
 * «Claude vil føre en betaling». The label comes from the route itself, in
 * bokmål (`key_post("føre en betaling")`), so it is Myntos saying what the
 * request does, not the agent. A request to file reads as a request, because
 * that is all it is: the person files on the MVA or the Skattemelding page.
 */
export function approvalHeading(approval: Pick<Approval, 'kind' | 'key_name' | 'label'>): string {
  if (approval.kind === 'filing') return `«${approval.key_name}» ber deg om ${approval.label}`;
  return `«${approval.key_name}» vil ${approval.label}`;
}

/**
 * Where the person files what a key asked them to file, and the button's words.
 *
 * Straight to the termin or the year, and to the right melding when a company
 * files two MVA-meldinger: the request is only useful if it lands where the
 * button is.
 */
export function filingPage(filing: Approval['filing']): { href: string; label: string } {
  if (filing?.type === 'skattemelding') {
    return { href: `/skattemelding/#${filing.aar}`, label: 'Gå til skattemeldingen' };
  }
  if (filing === null || filing.termin === null) return { href: '/mva/', label: 'Gå til MVA-siden' };
  const naering = filing.naering ? `${encodeURIComponent(filing.naering)}-` : '';
  return { href: `/mva/#${naering}${filing.aar}-${filing.termin}`, label: 'Gå til MVA-siden' };
}

/** Whether what is asked can be undone afterwards, for the line under the heading. */
export function isFinal(approval: Pick<Approval, 'scope'>): boolean {
  return approval.scope === 'post';
}

/**
 * The line under the heading that says what pressing «Godkjenn» sets off.
 *
 * A request that sends something out of Myntos says where it goes and with
 * whose login, because that is what the person is saying yes to: a key may
 * post on its own if they chose so, but nothing leaves Myntos without their
 * yes (docs/agents-and-api.md rule 5). A posting says it cannot be undone.
 * Null for what can be changed back.
 */
export function consequence(
  approval: Pick<
    Approval,
    | 'kind'
    | 'scope'
    | 'sends_out'
    | 'always_approve'
    | 'needs_id_porten'
    | 'is_psd2'
    | 'is_mottak_mail'
  > & { path?: string | null },
): string | null {
  if (approval.kind !== 'request') return null;
  if (approval.sends_out && approval.needs_id_porten) {
    return 'Når du godkjenner, sendes dette til Skatteetaten med din egen ID-porten-innlogging, som om du trykket på knappen selv.';
  }
  if (approval.sends_out) {
    return 'Når du godkjenner, sendes dette ut av Myntos, og det kan ikke hentes tilbake.';
  }
  if (approval.always_approve) {
    if (approval.path?.includes('/mottak/godkjente-avsendere')) {
      return 'Når du godkjenner, godkjennes avsenderen for fremtidige e-poster til Innboks (også e-post uten PDF-vedlegg). Ingen innloggingstilgang til regnskapet gis.';
    }
    if (approval.path?.includes('/mottak/masseimport')) {
      return 'Når du godkjenner, fjernes timegrensen på e-postmottak midlertidig for valgt tidsrom (opptil 72 timer) slik at mange bilag kan videresendes samtidig. Grensen slår seg på igjen automatisk.';
    }
    return 'Denne sikkerhetsendringen krever alltid din godkjenning før den utføres.';
  }
  if (approval.is_psd2) {
    return 'Når du godkjenner, får nøkkelen tilgang til bankopplysninger fra PSD2 (Open Banking) for denne forespørselen.';
  }
  if (approval.is_mottak_mail) {
    return 'Når du godkjenner, får nøkkelen lese e-poster, vedlegg og søppelpost i Innboks for denne forespørselen. E-post fra eksterne avsendere kan inneholde upålitelig tekst.';
  }
  if (isFinal(approval)) return 'Dette kan ikke angres når det er gjort, bare rettes med en ny postering.';
  return null;
}

/** Whether a waiting approval may also grant ongoing direct PSD2 bank access. */
export function canAllowPsd2Future(
  approval: Pick<Approval, 'kind' | 'is_own' | 'is_psd2' | 'sends_out' | 'key_psd2_read_allowed'>,
): boolean {
  return (
    approval.kind === 'request' &&
    approval.is_own &&
    approval.is_psd2 === true &&
    !approval.sends_out &&
    approval.key_psd2_read_allowed !== true
  );
}

/** Whether a waiting approval may also grant ongoing direct Mottatt email reading. */
export function canAllowMottakMailFuture(
  approval: Pick<
    Approval,
    'kind' | 'is_own' | 'is_mottak_mail' | 'sends_out' | 'key_mottak_mail_read_allowed'
  >,
): boolean {
  return (
    approval.kind === 'request' &&
    approval.is_own &&
    approval.is_mottak_mail === true &&
    !approval.sends_out &&
    approval.key_mottak_mail_read_allowed !== true
  );
}

/**
 * Whether the card should offer «Logg inn med ID-porten» before «Godkjenn».
 *
 * Only to the person who may approve it, for a request that goes with their
 * login, while they have none. Approving without one is refused and the
 * request still waits, so this saves a press rather than guarding anything.
 */
export function needsLogin(
  approval: Pick<Approval, 'kind' | 'is_own' | 'needs_id_porten' | 'id_porten_purpose'>,
  government: { available: boolean; logged_in: boolean; purposes?: readonly IdPortenPurpose[] },
): boolean {
  if (
    approval.kind !== 'request' ||
    !approval.is_own ||
    !approval.needs_id_porten ||
    !government.available
  ) {
    return false;
  }
  const purpose = approval.id_porten_purpose ?? null;
  if (purpose !== null && Array.isArray(government.purposes)) {
    return !government.purposes.includes(purpose);
  }
  return !government.logged_in;
}

// Where in the app the thing a request touches is shown, by the path it went
// to. Longest first, so /mva/spesifikasjoner wins over /mva.
const PAGES: [string, string, string][] = [
  ['/mva/registrering', '/mva-registrering/', 'Mva-registrering'],
  ['/mva/spesifikasjoner', '/mva-justeringer/', 'Mva-justeringer'],
  ['/skattemelding', '/skattemelding/', 'Skattemelding'],
  ['/aksjonaer', '/aksjonaer/', 'Aksjonærregisteroppgave'],
  ['/aarsregnskap', '/aarsregnskap/', 'Årsregnskap'],
  ['/inngaende-balanse', '/inngaende-balanse/', 'Inngående balanse'],
  ['/manuelt-bilag', '/manuelt-bilag/', 'Manuelt bilag'],
  ['/periodisering', '/periodisering/', 'Periodisering'],
  ['/laan', '/laan/', 'Lån og utbytte'],
  ['/utbytte', '/laan/#utbytte', 'Lån og utbytte'],
  ['/anlegg', '/anlegg/', 'Anlegg og avskrivning'],
  ['/saft/bilag', '/tidligere-program/', 'Tidligere regnskapsprogram'],
  ['/arsavslutning', '/arsavslutning/', 'Årsavslutning'],
  ['/landbruk/telling', '/buskap/', 'Buskap og lager'],
  ['/landbruk/uttak', '/private-uttak/', 'Private uttak'],
  ['/kontoplan', '/kontoplan/', 'Kontoplanen'],
  ['/dimensjoner', '/avdelinger/', 'Avdelinger'],
  ['/dimensjonsverdier', '/avdelinger/', 'Avdelinger'],
  ['/cashflow', '/kontantstrom/', 'Bokfør'],
  ['/faktura', '/faktura/', 'Faktura'],
  ['/mottak', '/innkommende/', 'Innboks'],
  ['/peppol/innkommende', '/innkommende/', 'Innboks'],
  ['/parties', '/parter/', 'Kunder og leverandører'],
  ['/betalinger/bankkobling', '/organisasjon/#bankintegrasjon', 'Bankintegrasjon'],
  ['/betalinger', '/betalinger/', 'Betalinger'],
  ['/likviditet', '/likviditet/', 'Likviditetsprognose'],
  ['/bank', '/bank/', 'Bankavstemming'],
  ['/mva', '/mva/', 'MVA'],
  ['/hent', '/organisasjon/#selskap', 'Selskapet'],
];

/** The page where the result of a request can be seen, or null for none. */
export function pageFor(path: string): { href: string; label: string } | null {
  const tail = path.replace(/^\/api\/v1\/companies\/\d+/, '');
  for (const [prefix, href, label] of PAGES) {
    if (tail === prefix || tail.startsWith(`${prefix}/`)) return { href, label };
  }
  return null;
}

/**
 * The fields a request sent, as label and value, for a person to read.
 *
 * The API's own field names: translating them would be a second description
 * of every route that writes, which is the thing the design avoids
 * (myntos.auth.approvals). Nested values are shown as JSON, money stays the
 * decimal string it was sent as, and an empty value is left out because it
 * says nothing.
 */
export function requestFields(body: unknown, query = ''): [string, string][] {
  const rows: [string, string][] = [];
  if (query.trim().length > 0) {
    const params = new URLSearchParams(query.startsWith('?') ? query.slice(1) : query);
    for (const [name, value] of params.entries()) {
      rows.push([`?${name}`, value]);
    }
  }
  if (body === null || body === undefined) return rows;
  if (typeof body !== 'object' || Array.isArray(body)) {
    rows.push(['innhold', typeof body === 'string' ? body : JSON.stringify(body, null, 2)]);
    return rows;
  }
  for (const [name, value] of Object.entries(body as Record<string, unknown>)) {
    if (value === null || value === undefined || value === '') continue;
    const shown =
      typeof value === 'string'
        ? value
        : typeof value === 'number' || typeof value === 'boolean'
          ? String(value)
          : JSON.stringify(value, null, 2);
    rows.push([name, shown]);
  }
  return rows;
}

/**
 * What happened when an approved request ran, in a sentence.
 *
 * A refusal carries the backend's own Norwegian `detail`, which is exactly
 * what the person needs: the route said no, and why.
 */
export function outcomeText(approval: Pick<Approval, 'status' | 'result' | 'attachments'>): string {
  if (approval.status === 'done') {
    const failed = approval.attachments.filter((item) => item.status >= 300);
    if (failed.length === 0) return 'Utført.';
    const names = failed.map((item) => `«${item.filename}»`).join(', ');
    return `Utført, men ${names} kom ikke i bilagsarkivet. Legg det ved selv på Bokfør.`;
  }
  if (approval.status === 'failed') {
    const result = approval.result;
    const detail =
      typeof result === 'object' &&
      result !== null &&
      typeof (result as { detail?: unknown }).detail === 'string'
        ? (result as { detail: string }).detail
        : null;
    return detail === null ? 'Myntos avviste det.' : `Myntos avviste det: ${detail}`;
  }
  if (approval.status === 'running') {
    return 'Den ble startet, men vi vet ikke om den ble fullført. Sjekk regnskapet før du ber om den igjen.';
  }
  return approvalStateLabel(approval.status);
}

/**
 * Whether a finished approval outcome box reads as green (`ok`) or red (`error`).
 *
 * Anything other than `done` (a refusal by Myntos or a run that did not report
 * completion) needs the person's attention and stays red.
 */
export function outcomeTone(approval: Pick<Approval, 'status'>): 'ok' | 'error' {
  return approval.status === 'done' ? 'ok' : 'error';
}

export interface OutcomeBanner {
  tone: 'ok' | 'error';
  heading: string;
  message: string;
  link: { href: string; label: string } | null;
}

/**
 * Content for the persistent outcome box on /godkjenning/ after an approval runs.
 *
 * Shown outside the waiting list so refreshing the list does not remove the
 * green or red confirmation right after «Godkjenn». A refused request changed
 * nothing in the books and therefore carries no link to the target page.
 */
export function outcomeBanner(
  approval: Pick<
    Approval,
    'kind' | 'key_name' | 'label' | 'status' | 'result' | 'attachments' | 'path'
  >,
  options: { enabledPsd2Future?: boolean; enabledMottakMailFuture?: boolean } = {},
): OutcomeBanner {
  const page =
    approval.status === 'done' || approval.status === 'running' ? pageFor(approval.path) : null;
  const baseMessage = outcomeText(approval);
  const enabledFuture =
    approval.status === 'done' &&
    (options.enabledPsd2Future === true || options.enabledMottakMailFuture === true);
  let message = baseMessage;
  if (options.enabledPsd2Future === true && approval.status === 'done') {
    message = `${baseMessage} Direkte PSD2-banktilgang er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.`;
  } else if (options.enabledMottakMailFuture === true && approval.status === 'done') {
    message = `${baseMessage} Direkte lesetilgang til e-post i Innboks er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.`;
  }
  const link = enabledFuture
    ? { href: '/organisasjon/#tilgang', label: 'Administrer tilgang' }
    : page === null
      ? null
      : { href: page.href, label: `Se ${page.label}` };
  return {
    tone: outcomeTone(approval),
    heading: approvalHeading(approval),
    message,
    link,
  };
}

/** «2 venter», for the menu. Empty when nothing waits, so the badge hides. */
export function waitingBadge(count: number): string {
  return count > 0 ? String(count) : '';
}
