/**
 * English translations for `/kvantesikkerhet/` (Kvantesikkerhet / Post-quantum
 * cryptography) and the cross-page links pointing to it.
 */

import type { TranslationBundle } from '../../types';

const EXACT: Record<string, string> = {
  // Links from index.astro and sikkerhet.astro
  'Kvantesikkerhet (PQC)': 'Post-quantum security (PQC)',

  // Page meta and hero
  'Kvantesikkerhet (PQC) i Myntos': 'Post-quantum cryptography (PQC) in Myntos',
  'Ærlig oversikt over kvantesikkerhet i Myntos: TLS 1.3 (X25519MLKEM768), AES-256-GCM på bilag og databasefelt, hva som er planlagt og hva som er klassisk.':
    'An honest overview of post-quantum security in Myntos: TLS 1.3 (X25519MLKEM768), AES-256-GCM for receipts and database fields, what is planned, and what remains classical.',
  'Kvantesikkerhet i Myntos': 'Post-quantum security in Myntos',
  'Regnskap, bilag og lønn skal oppbevares i fem år eller lenger etter bokføringsloven. Her viser vi helt åpent hva som er kvantesikkert i Myntos i dag, hvordan dataene dine lagres, hva vi jobber med videre, og hva som fortsatt bruker klassisk kryptografi og hvorfor.':
    'Accounting records, receipts, and payroll data must be retained for five years or more under Norwegian bookkeeping law. Here we explain openly what is post-quantum in Myntos today, how your data is stored, what is on our roadmap, and what still uses classical cryptography and why.',

  // Section 1: Why now
  'Hvorfor kvantesikkerhet betyr noe allerede nå': 'Why post-quantum security matters today',
  'Ingen har i dag en kvantedatamaskin som kan knekke vanlig internettkryptering i sanntid. Den reelle risikoen i dag heter «lagre nå, dekrypter senere» (harvest now, decrypt later): kryptert trafikk som fanges opp på nettet i dag kan lagres og åpnes om noen år dersom nøkkelutvekslingen kun brukte klassisk elliptisk kurve eller RSA.':
    'No one currently has a quantum computer that can break standard internet encryption in real time. The real risk today is "harvest now, decrypt later": encrypted traffic recorded on the network today can be stored and opened years from now if the key exchange used only classical elliptic curves or RSA.',
  'Derfor er vi nøye med begrepene og unngår upresise påstander om at «alt bruker kvantekryptering». Lagrede data bruker symmetrisk kryptering (':
    'That is why we are careful with terminology and avoid sweeping claims that "everything uses quantum encryption." Stored data uses symmetric encryption (',
  '), som allerede regnes som motstandsdyktig mot kvanteangrep. Ekte post-quantum-kryptografi (':
    '), which is already considered resistant to quantum attacks. True post-quantum cryptography (',
  ', NIST FIPS 203) brukes i nøkkelutvekslingen over nettverket. Der eksterne leverandører eller internettstandarder fortsatt er klassiske, sier vi fra rett ut nedenfor.':
    ', NIST FIPS 203) protects the network key exchange. Where third-party providers or internet standards are still classical, we state it plainly below.',

  // Section 2: Active today
  'Hva som er kvantesikkert i dag': 'What is post-quantum today',
  'Verifisert direkte mot driftsmiljøet i Norge og EØS. Alle produksjonsservere kjører OpenSSL 3.5 og moderne TLS 1.3 som tilbyr hybrid post-quantum nøkkelutveksling som standard.':
    'Verified directly against our production environment in Norway and the EEA. All production servers run OpenSSL 3.5 and modern TLS 1.3, advertising hybrid post-quantum key exchange by default.',
  'Forbindelse eller lag': 'Link or layer',
  Mekanisme: 'Mechanism',
  Status: 'Status',
  'Hva som er beskyttet': 'What is protected',
  'Nettleser til nettside og API': 'Browser to website and API',
  'Gjelder både': 'Applies to',
  'og': 'and',
  '(direkte til norsk server i Sandefjord uten mellomproxy for API-trafikk).':
    '(directly to our Norwegian server in Sandefjord with no intermediary proxy for API traffic).',
  'API-server til database (PostgreSQL)': 'API server to database (PostgreSQL)',
  'All trafikk mellom Myntos API-server i Norge og Neon PostgreSQL i Frankfurt (EØS) forhandler hybrid post-quantum nøkkelutveksling.':
    'All traffic between the Myntos API server in Norway and Neon PostgreSQL in Frankfurt (EEA) negotiates hybrid post-quantum key exchange.',
  'API-server til bilagslager (Cloudflare R2 EU)': 'API server to document storage (Cloudflare R2 EU)',
  'Opplasting og nedlasting av bilag, kvitteringer, logoer og SAF-T-arbeidskopier i EU.':
    'Uploads and downloads of receipts, vouchers, logos, and SAF-T working copies in the EU.',
  '(Vertex AI EU) og WireGuard 256-bits': '(Vertex AI EU) and WireGuard 256-bit',
  'KI kan slås helt av per selskap. Vertex AI i EU forhandler hybrid PQ TLS 1.3, og lokal norsk GPU-trafikk går gjennom en WireGuard-tunnel forsterket med 256-bits symmetrisk PresharedKey.':
    'AI can be turned off completely per company. Vertex AI in the EU negotiates hybrid PQ TLS 1.3, and local Norwegian GPU traffic travels over a WireGuard tunnel reinforced with a 256-bit symmetric PresharedKey.',
  'Offentlige og eksterne koblinger med PQC i dag': 'Government and external links with PQC today',
  'ID-porten (': 'ID-porten (',
  '), Ademico Peppol for EHF-faktura i Belgia (EØS) og utgående e-post (Cloudflare) forhandler allerede hybrid PQ mot serveren vår.':
    '), Ademico Peppol for EHF e-invoicing in Belgium (EEA), and outbound email (Cloudflare) already negotiate hybrid PQ with our server.',
  'Drift og administrasjon (SSH)': 'Operations and administration (SSH)',
  'All SSH-tilgang til produksjonsserveren bruker hybrid ML-KEM-768 nøkkelutveksling som standard.':
    'All SSH access to the production server negotiates hybrid ML-KEM-768 key exchange by default.',

  // Section 3: How data is saved
  'Hvordan dataene dine lagres': 'How your data is saved',
  'Lagrede data bruker ikke RSA eller elliptiske kurver, men symmetrisk kryptering. Med 256-bits nøkler beholder':
    'Stored data does not rely on RSA or elliptic curves; it uses symmetric encryption. With 256-bit keys,',
  'omtrent 128 bits effektiv sikkerhetsmargin selv mot Grovers kvantealgoritme, og regnes av NIST som kvantesikkert i hvile.':
    'retains roughly 128 bits of effective security margin even against Grover’s quantum algorithm, and is considered quantum-resistant at rest by NIST.',
  Lagringskryptering: 'Storage encryption',
  Vurdering: 'Assessment',
  Detaljer: 'Details',
  'Bilag, vedlegg, logoer og SAF-T-filer': 'Receipts, attachments, logos, and SAF-T files',
  konvoluttkryptering: 'envelope encryption',
  'Kvantesikker symmetrisk': 'Quantum-resistant symmetric',
  'Krypteres i applikasjonen med egen tilfeldig 256-bits nøkkel per fil før lagring i Cloudflare R2 (EU), i tillegg til R2 sin egen serverkryptering.':
    'Encrypted inside the application with a unique random 256-bit key per file before storage in Cloudflare R2 (EU), in addition to R2 server-side encryption.',
  'Sensitive databasefelt': 'Sensitive database fields',
  'med kolonnebundet AAD': 'with column-bound AAD',
  'Ansattes kontonumre og adresser, sykefraværsnotater, tredjepartsnøkler og full skatte-, mva- og årsregnskaps-XML krypteres i applikasjonen før skriving til PostgreSQL.':
    'Employee bank accounts and addresses, sick-leave notes, third-party connector keys, and full tax, VAT, and annual-accounts XML are encrypted in the application before writing to PostgreSQL.',
  'Passord, økter og API-nøkler': 'Passwords, sessions, and API keys',
  'Kvantesikker hash': 'Quantum-resistant hash',
  'Passord lagres kun som Argon2id-hash; økter, API-nøkler og invitasjoner lagres kun som SHA-256-hash.':
    'Passwords are stored only as Argon2id hashes; sessions, API keys, and invitations are stored only as SHA-256 hashes.',
  'Strukturerte regnskapsposter': 'Structured ledger entries',
  'Søkbare SQL-kolonner + Neon diskkryptering': 'Queryable SQL columns + Neon disk encryption',
  'Leverandørkryptert (AES-256)': 'Provider-encrypted (AES-256)',
  'Dato, kontonummer og beløp må kunne summeres i databasen for saldobalanse, mva og SAF-T. Databasen i Frankfurt beskyttes med AES-256 diskkryptering og streng selskapsisolasjon per forespørsel.':
    'Dates, account numbers, and amounts must remain queryable in the database for trial balances, VAT, and SAF-T. The Frankfurt database is protected with AES-256 disk encryption and strict per-request company isolation.',

  // Section 4: Not post-quantum yet
  'Hva som ikke er kvantesikkert ennå, og hvorfor': 'What is not post-quantum yet, and why',
  'Her er de faktiske begrensningene i dag, både det som står på vår egen plan og det som styres av eksterne parter og globale internettstandarder.':
    'Here are the real limitations today, both what is on our own roadmap and what depends on external providers and global internet standards.',
  Område: 'Area',
  'Dagens status': 'Current state',
  Kategori: 'Category',
  'Hvorfor, og hva det betyr i praksis': 'Why, and what it means in practice',
  'Enkelte eksterne API-er': 'Selected external APIs',
  Klassisk: 'Classical',
  'Ekstern leverandør': 'External provider',
  'Serveren vår tilbyr alltid': 'Our server always offers',
  ', men Maskinporten, OVHcloud AI Endpoints (brukt på enkelte valgfrie KI-nivåer), Vipps og Stripe svarer fortsatt med klassisk':
    ', but Maskinporten, OVHcloud AI Endpoints (used on some optional AI tiers), Vipps, and Stripe still respond with classical',
  '. Forbindelsene oppgraderes automatisk så snart hver leverandør aktiverer ML-KEM.':
    '. Those links will upgrade automatically as soon as each provider enables ML-KEM.',
  'Fernet-krypterte felt (128-bits)': 'Fernet-encrypted fields (128-bit)',
  'På planen': 'Planned',
  'Fødselsnummer i lønn, TOTP-hemmeligheter, ID-porten-tokens og webhook-nøkler bruker i dag 128-bits Fernet. Det regnes fortsatt som praktisk motstandsdyktig mot kvanteangrep, men står på planen vår å samle på 256-bits':
    'Payroll national IDs, TOTP secrets, ID-porten tokens, and webhook signing keys currently use 128-bit Fernet. This is still considered practically resistant to quantum attacks, and migrating them onto 256-bit',
  'for full CNSA 2.0-margin.': 'for full CNSA 2.0 margin is on our roadmap.',
  'Digitale signaturer og sertifikater': 'Digital signatures and certificates',
  Bransjestandard: 'Industry standard',
  'TLS-sertifikater, SSH-nøkler, passnøkler (WebAuthn), biometrisk mobilinnlogging og Maskinporten-JWT bruker klassiske signaturer i hele bransjen. Signaturer er ikke utsatt for «lagre nå, dekrypter senere», fordi forfalskning krever en kvantedatamaskin i selve øyeblikket tilkoblingen skjer.':
    'TLS certificates, SSH keys, passkeys (WebAuthn), mobile biometric login, and Maskinporten JWTs use classical signatures industry-wide. Signatures are not exposed to "harvest now, decrypt later", because forging them requires a quantum computer at the exact moment of connection.',
  'TLS 1.3-chiffer på API-opprinnelse': 'TLS 1.3 cipher on the API origin',
  'Go-standard': 'Go default',
  'Caddy (Go': 'Caddy (Go',
  ') velger': ') selects',
  'sammen med': 'alongside',
  'på maskinvare med AES-NI, mens Cloudflare-fronten velger':
    'on AES-NI hardware, while the Cloudflare edge selects',
  '. Begge er praktisk motstandsdyktige mot Grover-søk.':
    '. Both are practically resistant to Grover search.',

  // Section 5: Roadmap & verify
  'Hva som står på planen, og hvordan du kan sjekke selv':
    'What is on the roadmap, and how to verify it yourself',
  'På planen fremover': 'On the roadmap',
  'Fernet til AES-256-GCM:': 'Fernet to AES-256-GCM:',
  'Flytte gjenværende 128-bits Fernet-kolonner (fødselsnummer, TOTP, ID-porten-tokens og webhook-hemmeligheter) til 256-bits':
    'Migrate remaining 128-bit Fernet columns (national IDs, TOTP, ID-porten tokens, and webhook secrets) to 256-bit',
  'uten nedetid.': 'with zero downtime.',
  'ML-DSA-signaturer når økosystemet er klart:': 'ML-DSA signatures once the ecosystem is ready:',
  'Ta i bruk kvantesikre TLS-sertifikater, SSH-nøkler og WebAuthn-algoritmer så snart nettlesere, Let’s Encrypt, Apple/Android og Digdir støtter dem.':
    'Adopt post-quantum TLS certificates, SSH keys, and WebAuthn algorithms as soon as browsers, Let’s Encrypt, Apple/Android, and Digdir support them.',
  'Løpende sjekk av eksterne koblinger:': 'Ongoing checks of external links:',
  'Kontrollere Maskinporten, OVHcloud, Vipps og Stripe jevnlig og oppdatere denne siden etter hvert som flere slår på ML-KEM.':
    'Periodically re-test Maskinporten, OVHcloud, Vipps, and Stripe and update this page as more providers enable ML-KEM.',
  'Test selv fra terminalen': 'Verify from your terminal',
  'Med OpenSSL 3.5 eller nyere kan du selv bekrefte live at':
    'With OpenSSL 3.5 or newer, you can confirm live that',
  'forhandler hybrid post-quantum nøkkelutveksling:': 'negotiates hybrid post-quantum key exchange:',
  'Forventet svar:': 'Expected output:',
  'SECURITY.md på GitHub': 'SECURITY.md on GitHub',
};

const bundle: TranslationBundle = {
  exact: EXACT,
};

export default bundle;
