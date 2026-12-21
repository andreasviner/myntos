/**
 * English translations for `/status/` (Driftsstatus) and `/sikkerhet/`
 * (Sikkerhet og kryptering).
 */

import type { TranslationBundle } from '../../types';

const EXACT: Record<string, string> = {
  // --- /status/ ---
  'Driftsstatus for Myntos: sanntidsstatus og oppetid':
    'Myntos system status: live availability and uptime',
  'Sanntidssjekk av Myntos API, database, kryptert dokumentlager og tilkoblede tjenester, sammen med 90 dagers oppetidshistorikk og eventuelle driftsmeldinger.':
    'Live readiness checks for Myntos API, database, encrypted document storage, and connected services, along with 90-day uptime history and service notices.',
  'Oppdater nå': 'Refresh now',
  'Meld en feil': 'Report an issue',
  'Sjekker tjenestene …': 'Checking services …',
  'Henter sanntidsstatus fra api.myntos.no.': 'Fetching live status from api.myntos.no.',
  'Oppetid siste 90 dager': 'Uptime over the last 90 days',
  'Aktive driftsmeldinger': 'Active service notices',
  'Hver stolpe er en kalenderdag i norsk tid. Velg en dag for detaljer.':
    'Each bar represents one calendar day in Norwegian time (Europe/Oslo). Select a day for details.',
  Fargeforklaring: 'Legend',
  'Normal drift': 'Operational',
  Redusert: 'Degraded',
  Avbrudd: 'Outage',
  'Ingen måling': 'No data',
  'Daglig oppetid siste 90 dager': 'Daily uptime over the last 90 days',
  '90 dager siden': '90 days ago',
  'I dag': 'Today',
  'Hold over eller trykk på en dag for å se oppetid og svartid.':
    'Hover over or select a day to inspect uptime and database latency.',
  'Tjenester og komponenter': 'Services and components',
  'Live-status for kjernekomponenter og tilkoblede integrasjoner i Norge og EØS.':
    'Live status for core components and connected integrations in Norway and the EEA.',
  'Tidligere hendelser': 'Past incidents',
  'Løste driftsmeldinger og gjennomført vedlikehold de siste 90 dagene.':
    'Resolved incidents and completed maintenance from the last 90 days.',
  'Ingen registrerte driftshendelser de siste 90 dagene.':
    'No recorded service incidents in the last 90 days.',
  'Slik overvåker vi Myntos': 'How we monitor Myntos',
  'Selve denne statussiden leveres fra Cloudflare Workers, helt atskilt fra API-serveren i Norge. Hvis API-et eller databasen faller ut, forblir siden tilgjengelig og viser avbruddet med en gang. Automatiserte helsesjekker kjører hvert femte minutt og måler både tilgjengelighet og databasesvartid uten å berøre noen kundedata.':
    'This status page is served from Cloudflare Workers, completely separate from the API server in Norway. If the API or database goes down, this page stays reachable and reports the disruption immediately. Automated health probes run every five minutes and measure availability and database latency without touching customer data.',
  'Har du opplevd en feil som ikke står her?': 'Are you experiencing an issue not listed here?',
  'Send en feilmelding': 'Send a bug report',
  'eller skriv til': 'or email',
  '. Les mer om hvordan dataene dine beskyttes på': '. Read more about how your data is protected on',

  // --- /sikkerhet/ ---
  'Sikkerhet og kryptering i Myntos': 'Security and encryption in Myntos',
  'Regnskap, bilag og lønnsdata krever mer enn bare HTTPS. Her står nøyaktig hvordan Myntos krypterer data under overføring og ved lagring, hvor dataene ligger i EØS, og hva kryptering beskytter mot ved et eventuelt datainnbrudd.':
    'Accounting, receipts, and payroll data require more than HTTPS alone. Here is exactly how Myntos encrypts data in transit and at rest, where data is stored in the EEA, and what encryption protects against in the event of a breach.',
  'Se driftsstatus': 'View system status',
  Personvernerklæring: 'Privacy policy',
  'Aktiv kryptering i produksjon': 'Active production encryption',
  'Bekreftes direkte mot tjenesten (kun ja/nei-flagg, aldri nøkler eller kundedata).':
    'Verified live against the service (boolean flags only, never keys or customer data).',
  'Kryptert overføring (TLS 1.3 + PQC)': 'Encrypted transport (TLS 1.3 + PQC)',
  Aktiv: 'Active',
  'Bilag og vedlegg (AES-256-GCM)': 'Receipts & attachments (AES-256-GCM)',
  'Sjekker …': 'Checking …',
  'SAF-T og importfiler (AES-256-GCM)': 'SAF-T & import files (AES-256-GCM)',
  'Lønn, fravær og skatte-XML (AES-256-GCM)': 'Payroll, absence & tax XML (AES-256-GCM)',
  'Fødselsnummer i lønn (Fernet + HMAC)': 'Payroll national IDs (Fernet + HMAC)',
  'ID-porten og Altinn-tokens (Fernet)': 'ID-porten & Altinn tokens (Fernet)',
  'Totrinnsbekreftelse / TOTP (Fernet)': 'Two-factor auth / TOTP (Fernet)',
  'Webhook-signeringsnøkler (Fernet)': 'Webhook signing keys (Fernet)',
  'Hva som er kryptert og hvordan': 'What is encrypted and how',
  'Utover standard diskkryptering hos database- og lagringsleverandør krypterer Myntos dokumenter og sensitive felt direkte i applikasjonen før data forlater API-serveren. Hvert bruksområde har domeneseparerte nøkler utledet med HKDF-SHA256 og støtter nøkkelrotasjon uten nedetid.':
    'Beyond standard disk encryption at the database and storage providers, Myntos encrypts documents and sensitive fields inside the application before data leaves the API server. Each domain uses HKDF-SHA256 separated keys and supports zero-downtime key rotation.',
  Datatype: 'Data type',
  Kryptering: 'Encryption',
  'Beskytter mot': 'Protects against',
  'Bilag, kvitteringer, logoer og a-melding-XML':
    'Receipts, vouchers, logos, and A-melding XML',
  'AES-256-GCM konvoluttkryptering med egen tilfeldig 256-bits nøkkel per fil og objekt-AAD':
    'AES-256-GCM envelope encryption with a unique random 256-bit key per file and object-bound AAD',
  'Lekkasje fra R2-lagring, sikkerhetskopi av filer eller feilkonfigurert objektlager':
    'R2 storage leak, file backup exposure, or misconfigured object bucket',
  'SAF-T-filer og importarkiver (arbeidskopier)': 'SAF-T files and import archives (working copies)',
  'Blokkvis AES-256-GCM (64 KiB blokker med integritetskontroll mot avkorting og ombytting), slettes etter maksimalt 14 dager':
    'Chunked AES-256-GCM (64 KiB blocks authenticated against truncation and reordering), deleted within 14 days',
  'Innsyn i midlertidige migreringsfiler fra tidligere regnskapsprogram':
    'Unauthorized access to temporary migration uploads from prior accounting software',
  'Fødselsnummer og D-nummer (lønn og ID-porten)': 'National ID / D-number (payroll & ID-porten)',
  'Fernet-kryptering og nøklet HMAC-SHA256 for duplikatsjekk; vises aldri i klartekst eller logger':
    'Fernet encryption with keyed HMAC-SHA256 deduplication; never shown in plaintext or logs',
  'Databasedump, SQL-eksponering og uautorisert lesing av personnumre':
    'Database dump, SQL exposure, or unauthorized reading of national ID numbers',
  'Ansattes kontonummer, adresser, sykefraværsnotater, tredjepartsnøkler og skatte-/MVA-/årsregnskaps-XML':
    'Employee bank accounts, addresses, sick-leave notes, third-party connector keys, and tax/VAT/annual-accounts XML',
  'AES-256-GCM med kolonnebundet AAD i databasen (fail-closed for API-nøkler, OAuth-tokens og webhook-hemmeligheter til nettbutikk, betaling og kasse)':
    'AES-256-GCM with column-bound AAD in the database (fail-closed for webshop, payment, and POS API keys, OAuth tokens, and webhook secrets)',
  'Lekkasje av sensitive personopplysninger, kontonumre, tilgangsnøkler til eksterne tjenester og innsendte skatteopplysninger fra databasen':
    'Database exposure of sensitive personal records, bank account numbers, external service access keys, and statutory filings',
  'Passord, API-nøkler og økter': 'Passwords, API keys, and sessions',
  'Argon2id for passord; SHA-256-hash for økter, API-nøkler og invitasjoner (aldri lagret i klartekst)':
    'Argon2id for passwords; SHA-256 hashes for sessions, API keys, and invitations (never stored in plaintext)',
  'Gjenbruk av passord eller kapring av aktive nøkler ved databaselekkasje':
    'Password reuse or hijacking of active tokens after a database leak',
  'Totrinnsbekreftelse (TOTP), webhooks, e-postinnboks og ID-porten-tokens':
    'Two-factor auth (TOTP), webhooks, email inbox credentials, and ID-porten tokens',
  'Fernet-kryptering med fail-closed (tjenesten nekter lagring uten gyldig nøkkel)':
    'Fail-closed Fernet encryption (refuses to store anything without a valid key)',
  'Misbruk av 2FA-hemmeligheter, signering eller tilgang til offentlige innleveringer':
    'Abuse of 2FA seeds, webhook signatures, or government filing sessions',
  'Trafikk i nettverket': 'Network traffic',
  'TLS 1.3 (HTTPS) med hybrid kvantesikker nøkkelutveksling (PQC, X25519MLKEM768), HSTS og strenge sikkerhetsheadere på både frontend og API':
    'TLS 1.3 (HTTPS) with hybrid post-quantum key exchange (PQC, X25519MLKEM768), HSTS, and strict security headers across frontend and API',
  'Avlytting, manipulering og «lagre nå, dekrypter senere»-angrep under overføring':
    'Eavesdropping, tampering, and harvest-now, decrypt-later attacks in transit',
  'Hva kryptering beskytter mot, og hvor grensen går':
    'What encryption protects against, and where the boundary lies',
  'Beskyttet ved lagrings- og databasebrudd:': 'Protected in storage and database breaches:',
  'Fordi bilag, importfiler, fødselsnumre, kontonumre, sykefraværsnotater, hemmeligheter og skatte-XML krypteres av applikasjonen før lagring, er en lekket R2-bøtte eller en kompromittert databasedump uleselig uten krypteringsnøklene fra API-serveren.':
    'Because receipts, import files, national IDs, bank accounts, sick-leave notes, secrets, and statutory tax XML are encrypted inside the application before storage, a leaked R2 bucket or compromised database dump cannot be read without the encryption keys on the API server.',
  'Hvorfor ikke absolutt alle regnskapstall er nullkunnskapskryptert:':
    'Why not every ledger figure is zero-knowledge encrypted:',
  'Et norsk regnskapsprogram må kunne summere hovedbok, beregne saldobalanse, kontrollere MVA-terminer, generere SAF-T og sende EHF, a-melding og skattemelding fra serveren. Derfor lagres strukturerte posteringstall (dato, konto og beløp) søkbare i PostgreSQL i Frankfurt (EØS), beskyttet av diskkryptering hos leverandør, streng selskapsisolasjon per forespørsel, tilgangskontroll på rollenivå og uforanderlige bilag etter bokføringsloven.':
    'A Norwegian accounting system must sum ledgers, compute trial balances, validate VAT periods, generate SAF-T exports, and submit EHF, A-melding, and tax returns from the server. Structured ledger figures (date, account, amount) therefore remain queryable in PostgreSQL in Frankfurt (EEA), protected by provider encryption at rest, strict per-request company isolation, role-based access control, and immutable vouchers under Norwegian bookkeeping law.',
  'Null kundedata i feillogger:': 'Zero customer data in error logs:',
  'Tekniske feil på server og i nettleser logges til intern drift kun som kodemaler og stacktraces uten selskapsnavn, beløp, orgnr eller personopplysninger.':
    'Server and browser errors are recorded for internal operations strictly as code templates and stack traces, with no company names, amounts, organisation numbers, or personal data.',
  'Lagring i Norge og EØS': 'Data residency in Norway and the EEA',
  'Del av tjenesten': 'Service layer',
  Lokasjon: 'Location',
  Merknad: 'Notes',
  'Myntos API-server': 'Myntos API server',
  'Sandefjord, Norge (Gigahost AS)': 'Sandefjord, Norway (Gigahost AS)',
  'Norskeid infrastruktur, direkte TLS 1.3 med PQC (X25519MLKEM768) uten mellomproxy for API-trafikk':
    'Norwegian-owned infrastructure, direct TLS 1.3 with PQC (X25519MLKEM768) without an intermediary proxy for API traffic',
  'Database (PostgreSQL)': 'Database (PostgreSQL)',
  'Frankfurt, Tyskland (EØS)': 'Frankfurt, Germany (EEA)',
  'Kryptert lagring med løpende gjenopprettingspunkt (PITR)':
    'Encrypted storage with continuous point-in-time recovery (PITR)',
  'Bilagsarkiv og arbeidskopier': 'Receipt archive & working copies',
  'Cloudflare R2 (EU-jurisdiksjon)': 'Cloudflare R2 (EU jurisdiction)',
  'Låst til': 'Locked to',
  'pluss AES-256-GCM applikasjonskryptering': 'plus AES-256-GCM application-level encryption',
  'EHF / Peppol': 'EHF / Peppol',
  'Belgia (EØS, Ademico)': 'Belgium (EEA, Ademico)',
  'Kun ved aktivert EHF-sending eller mottak': 'Only when EHF sending or receiving is enabled',
  'Innebygd KI (valgfritt)': 'Built-in AI (optional)',
  'Norge og EU/EØS': 'Norway and EU/EEA',
  'Kan slås helt av per selskap; ingen trening på kundedata og ingen lagring av prompter':
    'Can be turned off completely per company; no training on customer data and no prompt retention',
  'Rapporter en sårbarhet': 'Report a vulnerability',
  'Kildekoden til kjernen i Myntos er offentlig tilgjengelig slik at hvem som helst kan ettergå sikkerhets- og krypteringskoden. Finner du en sårbarhet, ber vi deg melde fra privat til':
    'The core source code of Myntos is publicly available so anyone can audit our security and encryption implementation. If you discover a vulnerability, please report it privately to',
  'eller via GitHubs private sårbarhetsrapportering, aldri i en offentlig sak. Vi tar sikte på å svare innen 72 timer.':
    'or via GitHub private vulnerability reporting, never in a public issue. We aim to respond within 72 hours.',
  'Les sikkerhetspolicyen (SECURITY.md)': 'Read the security policy (SECURITY.md)',
};

const bundle: TranslationBundle = {
  exact: EXACT,
};

export default bundle;
