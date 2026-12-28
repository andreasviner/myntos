/**
 * English translation bundle for legal & privacy pages:
 * `/ansvar/`, `/personvern/`, and `/vilkar/`.
 */

import type { TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { PUBLIC_SUBPROCESSORS_EXACT } from "./public_subprocessors";
import { KR_AMOUNT_PATTERN } from './public_helpers';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  ...PUBLIC_SUBPROCESSORS_EXACT,
  "Lagret i EØS": "Stored in the EEA",
  "Vilkårene for vår rolle som databehandler står i": "The terms governing our role as data processor are set out in the",
  "databehandleravtalen (GDPR art. 28)": "data processing agreement (GDPR Art. 28)",
  "3f4. Tredjepartskoblinger mot nettbutikk, betaling og kasse": "3f4. Third-party webshop, payment, and POS connections",
  "Kun aggregerte regnskapstall (ingen sluttkundedata); krypterte nøkler": "Aggregated accounting totals only (zero shopper PII); encrypted keys",
  "En eier eller administrator kan valgfritt koble selskapet til egne nettbutikker, betalingsformidlere eller kassasystemer (for eksempel Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp eller et eget kassasystem via signert webhook) under": "An owner or administrator may optionally connect the company to external webshops, payment gateways, or POS systems (such as Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, or a custom POS via signed webhook) under",
  ". Disse tjenestene velges og avtales direkte av selskapet, og er": ". These services are chosen and contracted directly by the company, and are",
  "underdatabehandlere av Lindeman Technologies AS. Selskapet er selv behandlingsansvarlig for avtalen med leverandøren det kobler til, inkludert eventuell behandling utenfor EØS hos leverandøren.": "sub-processors of Lindeman Technologies AS. The company is independently the data controller for its agreement with the connected provider, including any processing outside the EEA at that provider.",
  "Myntos bruker kun lesetilgang der leverandøren støtter det, og lagrer utelukkende": "Myntos uses read-only access where supported by the provider, and stores exclusively",
  "aggregerte regnskapstall": "aggregated accounting totals",
  "(dagssalg og oppgjør fordelt på mva-satser, refusjoner, gebyrer, netto utbetaling og referanse) i databasen vår i EØS. Myntos lagrer": "(daily sales and settlements split by VAT rate, refunds, fees, net payout, and reference) in our EEA database. Myntos stores",
  "navn, e-postadresser, telefonnumre, adresser eller kortnumre til sluttkundene i nettbutikken eller kassen.": "no names, email addresses, phone numbers, addresses, or card numbers of end-customers from the webshop or POS.",
  "API-nøkler, OAuth-tokens og signeringshemmeligheter for webhooks krypteres på applikasjonsnivå med AES-256-GCM (med kolonnebundet AAD) og slettes umiddelbart når tilkoblingen fjernes eller når selskapet slettes. Synkroniserte oppgjør havner i": "API keys, OAuth tokens, and webhook signing secrets are encrypted at the application layer with AES-256-GCM (using column-bound AAD) and deleted immediately when the connection is removed or the company is deleted. Synced settlements land in",
  "for gjennomsyn som standard. Selv om automatisk bokføring slås på for entydige oppgjør i NOK, ligger bokførings- og dokumentasjonsansvaret (inkludert oppbevaring av Z-rapporter fra godkjent kassasystem etter kassasystemlova og bokføringsloven § 13) alltid hos selskapet.": "for review by default. Even when automatic booking is enabled for unambiguous NOK settlements, bookkeeping and documentation responsibility (including retaining Z-reports from a cash register compliant with the Cash Register Systems Act and Bookkeeping Act § 13) always remains with the company.",
  "3f5. Mobilappen: kjørebok med GPS, biometri og deling": "3f5. Mobile app: GPS mileage logbook, biometrics, and file sharing",
  "Posisjon kun under aktiv kjøretur; rå GPS-spor lagres aldri på server": "Location only during active trips; raw GPS tracks are never stored on servers",
  "Når du bruker den valgfrie funksjonen": "When you use the optional feature",
  "GPS-kjøretur": "GPS trip",
  "i Myntos-appen på iOS eller Android, henter appen presis posisjon utelukkende mens en kjøretur er aktivt startet av deg (inkludert når skjermen er låst under turen, vist via låseskjermstatus og systemets posisjonsindikator). Appen ber aldri om bakgrunnstilgang til posisjon utenom aktive kjøreturer.": "in the Myntos app on iOS or Android, the app accesses precise location exclusively while you have actively started a drive (including while your screen is locked during the trip, shown via the lock-screen status and system location indicator). The app never requests background location access outside active drives.",
  "Rå GPS-koordinater og kjøreruter lagres aldri på Myntos sine servere og slettes fra enheten når turen stoppes. Kun start- og sluttkoordinatene slås opp direkte fra telefonen mot": "Raw GPS coordinates and routes are never stored on Myntos servers and are removed from the device when the trip ends. Only the start and end coordinates are looked up directly from the phone against",
  "Kartverkets åpne norske adresse-API": "Kartverket's public Norwegian address API",
  ", Norge) for å foreslå norsk gateadresse. Bare det sammendraget du selv bekrefter og lagrer (dato, fra- og til-adresse, antall kilometer, formål og eventuelt registreringsnummer) lagres i selskapets regnskap etter bokføringsloven § 13.": ", Norway) to suggest a Norwegian street address. Only the summary that you review and save (date, start and end address, distance in kilometres, business purpose, and optional vehicle registration) is stored in the company's books under section 13 of the Norwegian Bookkeeping Act.",
  "Biometrisk innlogging (Face ID, Touch ID eller Android-biometri) lagrer en privat nøkkel lokalt i enhetens sikre nøkkelring (Keychain eller Keystore); kun den offentlige nøkkelen registreres hos Myntos. Kamera, bildebibliotek, posisjon og deling av bilagsfiler fra andre apper brukes utelukkende til regnskapsfunksjonene du selv starter, aldri til annonsering eller sporing.": "Biometric sign-in (Face ID, Touch ID, or Android Biometrics) stores a private key locally inside the device's secure Keychain or Keystore; only the public key is registered with Myntos. Camera, photo library, location, and receipt file sharing from other apps are used solely for the accounting features you initiate, never for advertising or tracking.",
  "Tredjepartsnøkler, OAuth-tokens og webhook-hemmeligheter for tilkoblede nettbutikker, betalingsformidlere og kassasystemer krypteres på applikasjonsnivå med AES-256-GCM og slettes umiddelbart ved frakobling eller sletting av selskapet.": "Third-party API keys, OAuth tokens, and webhook secrets for connected webshops, payment gateways, and POS systems are encrypted at the application layer with AES-256-GCM and deleted immediately on disconnect or company deletion.",
  "databehandleravtalen": "the data processing agreement",
  "Prisen er den som står ved planen, med 25 % merverdiavgift, og faktureres enten månedlig eller årlig på forskudd (årsbetaling gir 12 måneder til pris av 11, altså 1 måned gratis) med 14 dagers forfall fra": "The price is the amount shown next to the plan, plus 25% VAT, invoiced either monthly or yearly in advance (yearly billing gives 12 months for the price of 11, i.e. 1 month free) with 14-day payment terms from",
  "Du kan bytte plan, bytte mellom månedlig og årlig fakturering eller si opp abonnementet når som helst uten bindingstid utover allerede påbegynt fakturaperiode. Oppgraderer du til en større plan midt i en måned eller et år, gjelder den høyere ukekvoten med en gang og mellomlegget (forholdsmessig for gjenstående dager i en årsperiode) faktureres umiddelbart. Bytter du fra månedlig til årlig fakturering, starter en ny 12-måneders periode med fradrag for ubrukt del av påbegynt måned. Bytter du til en rimeligere plan eller fra årlig til månedlig, gjelder endringen fra neste fakturaperiode uten ekstra kostnad nå. Ved oppsigelse beholder selskapet planen ut inneværende fakturaperiode, og det utstedes ingen ny faktura. Allerede påbegynt periode og mellomlegg ved oppgradering refunderes ikke.": "You can switch plans, change between monthly and yearly billing, or cancel your subscription at any time with no lock-in beyond the billing period already started. Upgrading mid-month or mid-year applies the higher weekly quota immediately and bills the difference (pro-rata for remaining days in a yearly period) right away. Switching from monthly to yearly starts a new 12-month period with a pro-rata credit for the unused portion of the running month. Switching to a lower plan or from yearly to monthly takes effect from the next billing period at no extra cost now. Upon cancellation, the company keeps the plan until the end of the current billing period and no further invoice is issued. Started periods and upgrade differences are non-refundable.",
  // ===========================================================================
  // /ansvar/: Disclaimer & terms of use
  // ===========================================================================
  Ansvar: 'Liability',
  'Ansvarsfraskrivelse og bruksvilkår': 'Disclaimer and terms of use',
  'Kort og rett frem om garanti, rådgivning og hva som er ditt ansvar når du fører regnskap med Myntos.':
    'Plain and straightforward on warranty, advice, and what your responsibilities are when keeping accounts with Myntos.',
  'All bruk av Myntos skjer på eget ansvar og egen risiko.':
    'All use of Myntos is at your own responsibility and your own risk.',
  'Myntos utvikles, lisensieres og driftes på myntos.no av':
    'Myntos is developed, licensed, and operated at myntos.no by',
  '(org.nr. 938 193 045). Ved å bruke Myntos, altså programvaren, nettstedet eller andre deler av tjenesten, aksepterer du disse vilkårene. Aksepterer du dem ikke, skal du ikke bruke programvaren.':
    '(org. no. 938 193 045). By using Myntos, meaning the software, the website, or any other part of the service, you accept these terms. If you do not accept them, you must not use the software.',
  '1. Ingen garanti: leveres «som den er»': '1. No warranty: provided "as is"',
  'Myntos leveres': 'Myntos is provided',
  '«som den er»': '"as is"',
  'og «som tilgjengelig», uten noen form for garanti, verken uttrykt eller underforstått. Programvaren er under aktiv utvikling og':
    'and "as available", without warranty of any kind, whether express or implied. The software is under active development and',
  'kan inneholde feil': 'may contain errors',
  ', også i regnskapslogikk, MVA-beregninger, lønn, KI-forslag, SAF-T-eksport og innleveringer til myndighetene.':
    ', including in accounting logic, VAT calculations, payroll, AI suggestions, SAF-T exports, and filings to the authorities.',
  '2. Ikke rådgivning': '2. Not professional advice',
  'Ingenting programmet produserer, verken beregninger, rapporter, valideringsresultater, KI-forslag eller genererte meldinger, utgjør':
    'Nothing produced by the software, whether calculations, reports, validation results, AI suggestions, or generated filings, constitutes',
  'regnskaps-, skatte- eller juridisk rådgivning': 'accounting, tax, or legal advice',
  '. Lindeman Technologies AS og selskapets styremedlemmer, ansatte og bidragsytere er ikke din regnskapsfører, revisor eller rådgiver, og det oppstår ikke noe oppdragsforhold ved bruk av programvaren. Søk kvalifisert profesjonell hjelp for din konkrete situasjon.':
    '. Lindeman Technologies AS and its directors, employees, and contributors are not your accountant, auditor, or advisor, and no engagement relationship is created by using the software. Seek qualified professional help for your specific situation.',
  '3. Ditt ansvar': '3. Your responsibility',
  'Du er alene ansvarlig for at': 'You are solely responsible for ensuring that',
  'alt du bokfører og alt du sender inn': 'everything you record and submit',
  'til Skatteetaten, Altinn eller andre myndigheter er riktig og fullstendig.':
    'to Skatteetaten, Altinn, or other authorities is accurate and complete.',
  'Du må': 'You must',
  'kontrollere hver innlevering før den sendes': 'review every filing before it is submitted',
  '. Programvaren forbereder meldinger, men innsendingen og innholdet er juridisk sett ditt.':
    '. The software prepares filings, but legally the submission and its contents are yours.',
  'Du er ansvarlig for egne': 'You are responsible for your own',
  'frister, bokførings-, oppbevarings- og rapporteringsplikter':
    'deadlines and bookkeeping, retention, and reporting obligations',
  'etter norsk lov.': 'under Norwegian law.',
  'Du er ansvarlig for': 'You are responsible for',
  sikkerhetskopier: 'backups',
  'av egne data og for å sikre egne påloggingsopplysninger og Maskinporten-nøkler.':
    'of your own data and for securing your own login credentials and Maskinporten keys.',
  '4. Ansvarsbegrensning': '4. Limitation of liability',
  'Så langt gjeldende rett tillater det, er Lindeman Technologies AS (org.nr. 938 193 045) og selskapets styremedlemmer, ansatte, utviklere, bidragsytere og rettighetshavere':
    'To the fullest extent permitted by applicable law, Lindeman Technologies AS (org. no. 938 193 045) and its directors, employees, developers, contributors, and rightsholders are',
  'ikke ansvarlige for noe krav, tap eller annen forpliktelse':
    'not liable for any claim, loss, or other obligation',
  'som oppstår i forbindelse med programvaren eller bruken av den, herunder direkte og indirekte tap, tap av data, tapt fortjeneste, uriktige eller forsinkede innleveringer, endringsvedtak,':
    'arising out of or in connection with the software or its use, including direct and indirect losses, loss of data, lost profits, inaccurate or late filings, reassessment decisions,',
  'tilleggsskatt, tvangsmulkt': 'additional tax (tilleggsskatt), enforcement fines (tvangsmulkt)',
  ', gebyrer, renter eller andre sanksjoner fra myndighetene.':
    ', fees, interest, or other sanctions imposed by the authorities.',
  'Eventuelle krav knyttet til Myntos kan kun rettes mot':
    'Any claim relating to Myntos may be directed solely against',
  ', og aldri personlig mot styremedlemmer, ansatte, utviklere eller bidragsytere. I den grad direkte ansvar ikke kan utelukkes etter ufravikelig norsk lov, er det samlede ansvaret til Lindeman Technologies AS begrenset til det du har betalt til selskapet for tjenesten de siste 12 månedene (0 kr dersom du bare bruker gratistjenesten eller selvhoster programvaren). Ingenting her begrenser ansvar for forsett, grov uaktsomhet eller ufravikelig forbrukerlovgivning.':
    ', and never personally against directors, employees, developers, or contributors. To the extent direct liability cannot be excluded under mandatory Norwegian law, the total aggregate liability of Lindeman Technologies AS is capped at what you paid to the company for the service during the preceding 12 months (NOK 0 if you only use the free service or self-host the software). Nothing here limits liability for wilful misconduct, gross negligence, or mandatory consumer protection legislation.',
  '5. Tredjepartstjenester': '5. Third-party services',
  'Programvaren integrerer mot tjenester som driftes av andre (Skatteetaten, Altinn, Digdir/Maskinporten, skyleverandører, KI-leverandører, bankkobling samt valgte nettbutikk-, betalings- og kassasystemer). Lindeman Technologies AS har verken kontroll over eller ansvar for disse tjenestene, deres tilgjengelighet, mva-oppsett, kassasystemgodkjenning eller endringer i deres API-er og vilkår.':
    'The software integrates with services operated by third parties (Skatteetaten, Altinn, Digdir/Maskinporten, cloud providers, AI providers, open-banking connections, and merchant-selected webshop, payment, and POS systems). Lindeman Technologies AS has neither control over nor responsibility for these services, their availability, VAT setup, cash-register certification, or changes to their APIs and terms.',
  '6. Lisens': '6. License',
  'Kildekoden er offentlig og lisensiert under': 'The source code is publicly available and licensed under',
  ': du kan lese, kjøre, endre og drifte den selv, men ikke tilby Myntos til andre som en driftet tjeneste. Lisensen har sin egen ansvarsfraskrivelse og ansvarsbegrensning (avsnittet «No Liability»). Ved motstrid om selve koden går lisensteksten foran.':
    ': you may read, run, modify, and self-host it, but not offer Myntos to others as a hosted service. The license has its own disclaimer of warranty and limitation of liability (the "No Liability" section). In the event of conflict regarding the code itself, the license text prevails.',

  // ===========================================================================
  // /personvern/: Privacy policy
  // ===========================================================================
  'Personvernerklæring | Myntos': 'Privacy policy | Myntos',
  'Myntos er et regnskapsprogram. Tallene dine er ikke en inntektskilde for oss. Her står nøyaktig hva vi lagrer, hvorfor, hvor lenge og hvem som har tilgang.':
    'Myntos is an accounting program. Your numbers are not a revenue stream for us. Here is exactly what we store, why, for how long, and who has access.',
  Hovedpunkter: 'Highlights',
  'Ingen sporing': 'No tracking',
  'Full eksport': 'Full export',
  'Sist oppdatert 30. november 2026.': 'Last updated 30 November 2026.',
  'Sist oppdatert 2. desember 2026.': 'Last updated 2 December 2026.',
  'Sist oppdatert 6. desember 2026.': 'Last updated 6 December 2026.',
  'Sist oppdatert 21. desember 2026.': 'Last updated 21 December 2026.',
  'Sist oppdatert 25. desember 2026.': 'Last updated 25 December 2026.',
  Innholdsfortegnelse: 'Table of contents',
  '1. Behandlingsansvarlig': '1. Data controller',
  '2. Ingen sporing': '2. No tracking',
  '3. Hva vi lagrer om deg': '3. What we store about you',
  '4. Behandlingsgrunnlag': '4. Legal basis for processing',
  '5. Informasjonskapsler': '5. Cookies',
  '6. Hvem har tilgang': '6. Who has access',
  '7. Hvor dataene lagres': '7. Where data is stored',
  '8. Hvor lenge vi lagrer': '8. How long we retain data',
  '9. Sikkerhet': '9. Security',
  '10. Dine rettigheter': '10. Your rights',
  '11. Barn': '11. Children',
  '12. Endringer': '12. Changes',
  'Kort oppsummert': 'In short',
  'Vi selger, leier ut eller deler aldri dataene dine, heller ikke anonymisert eller aggregert.':
    'We never sell, rent, or share your data, not even in anonymised or aggregated form.',
  'Ingen annonser, ingen sporing og ingen analyseverktøy i Myntos.':
    'No ads, no tracking, and no analytics tools in Myntos.',
  'Regnskapstallene dine trener ingen modeller, verken våre eller andres.':
    'Your accounting figures never train any models, neither ours nor anyone else\'s.',
  'Vi bruker ingenting fra regnskapet til å gjøre Myntos bedre, med mindre selskapet selv velger å dele det. Standard er ingenting.':
    'We use nothing from your books to improve Myntos unless the company explicitly chooses to share it. The default is nothing.',
  'Vi bruker bare en nødvendig informasjonskapsel, som holder deg innlogget.':
    'We use only one essential cookie, which keeps you signed in.',
  'Data lagres i EØS.': 'Data is stored in the EEA.',
  'Gir dere en egen KI-assistent en nøkkel, henter den regnskapet selv, og modellen dere valgte avgjør hvor det havner. Myntos sender det ikke noe sted.':
    'If you give your own AI assistant an API key, it fetches the books itself, and the model you chose determines where that data goes. Myntos does not send it anywhere.',
  'Du kan hente ut alt du har lagt inn, og du kan få kontoen slettet.':
    'You can export everything you have entered, and you can have your account deleted.',
  'Behandlingsansvarlig for personopplysningene som beskrives her, er':
    'The data controller for the personal data described here is',
  '(org.nr. 938 193 045), som driver Myntos på myntos.no. Spørsmål om personvern, innsyn eller sletting sendes til':
    '(org. no. 938 193 045), which operates Myntos at myntos.no. Questions about privacy, access, or erasure may be sent to',
  'Kjører du Myntos på egen infrastruktur, gjelder ikke denne erklæringen. Da er det du som er behandlingsansvarlig, og vi har ingen tilgang til noe av det du lagrer.':
    'If you run Myntos on your own infrastructure, this policy does not apply. In that case you are the data controller, and we have no access to anything you store.',
  'Verken de offentlige nettsidene på myntos.no, de innloggede regnskapssidene (bilag, faktura, lønn, mva, skattemelding, analyse, KI og innstillinger), portalene for ansatte og timelister eller den anonyme':
    'Neither the public pages on myntos.no, the signed-in accounting pages (vouchers, invoices, payroll, VAT, tax returns, analysis, AI, and settings), the employee and timesheet portals, nor the anonymous',
  tilbakemeldingssiden: 'feedback page',
  'laster analyseverktøy, annonsenettverk, sosiale delingsknapper eller andre sporingsskript. Vi bygger ingen profil av deg fra det du gjør i programmet, og vi bruker aldri data fra Myntos til annonsering eller markedsføring.':
    'load analytics tools, advertising networks, social share buttons, or other tracking scripts. We do not build any profile of you from what you do in the application, and we never use data from Myntos for advertising or marketing.',
  'Vis alle underpunkter': 'Expand all subsections',
  'Fold sammen underpunkter': 'Collapse all subsections',
  'Hvert område under er foldet sammen så det er lett å finne akkurat det du lurer på. Alt innhold er søkbart og åpnes automatisk ved direkte lenke.':
    'Each area below is collapsed so it is easy to find exactly what you are looking for. All content is searchable and expands automatically via direct links.',
  '3a. Kontoopplysninger': '3a. Account details',
  'Navn, e-postadresse og Argon2id-passordhash': 'Name, email address, and Argon2id password hash',
  'Når du oppretter en konto, lagrer vi navnet og e-postadressen du oppgir, tidspunktet kontoen ble opprettet, om e-postadressen er bekreftet, og tidspunktet for siste innlogging. Har du passord, lagrer vi':
    'When you create an account, we store the name and email address you provide, when the account was created, whether the email address is verified, and the time of your last sign-in. If you have a password, we',
  aldri: 'never',
  'passordet, bare en Argon2id-hash av det, som ikke kan regnes tilbake. Vi teller også mislykkede innloggingsforsøk, slik at en konto kan låses midlertidig etter gjentatt gjetting.':
    'store the password itself, only an Argon2id hash of it, which cannot be reversed. We also count failed sign-in attempts so an account can be temporarily locked after repeated guessing.',
  '3b. Innlogging med Google eller Microsoft': '3b. Sign-in with Google or Microsoft',
  'Kun bruker-ID, e-post og navn via OpenID Connect (Google Limited Use)':
    'Only user ID, email, and name via OpenID Connect (Google Limited Use)',
  'Velger du å logge inn med en av disse, gjør vi det gjennom OpenID Connect og mottar bare det som er nødvendig for å vite hvem du er: leverandørens':
    'If you choose to sign in with one of these providers, we authenticate through OpenID Connect and receive only what is needed to identify you: the provider\'s',
  'stabile brukeridentifikator': 'stable user identifier',
  '(«sub»), e-postadressen din, om leverandøren har bekreftet den, og navnet ditt. Det er alt.':
    '("sub"), your email address, whether the provider has verified it, and your name. That is all.',
  'Vi ber': 'We do',
  ikke: 'not',
  'om tilgang til e-posten, kalenderen, kontaktene, filene eller noe annet innhold hos leverandøren, og vi kan ikke lese noe av det.':
    'request access to your email, calendar, contacts, files, or any other content with the provider, and we cannot read any of it.',
  'Opplysningene brukes bare til å identifisere kontoen din i Myntos, aldri til annonser, profilering, videresalg eller modelltrening.':
    'This information is used solely to identify your account in Myntos, never for ads, profiling, resale, or model training.',
  'Vi lagrer ikke leverandørens tilgangstokener etter at innloggingen er ferdig. Selve innloggingsflyten lagrer en kortlevd, engangsbrukt teknisk tilstand (state, nonce, PKCE) som utløper i løpet av minutter.':
    'We do not store the provider\'s access tokens after sign-in completes. The sign-in flow itself stores a short-lived, single-use technical state (state, nonce, PKCE) that expires within minutes.',
  'Du kan fjerne koblingen og fortsette med passord, eller motsatt. Kontoen, medlemskapene og regnskapet er de samme.':
    'You can unlink the provider and continue with a password, or vice versa. Your account, memberships, and books remain the same.',
  'Vi kobler en ny leverandørinnlogging til en konto som finnes fra før, bare når leverandøren bekrefter at e-postadressen er verifisert, eller når du selv kobler den til fra':
    'We link a new provider sign-in to an existing account only when the provider confirms that the email address is verified, or when you explicitly link it yourself from',
  'mens du er logget inn. Ellers ville en uverifisert adresse vært en vei inn i andres konto. En konto som logger inn med BankID, får aldri Google eller Microsoft koblet til seg (se b2).':
    'while signed in. Otherwise, an unverified address could become a way into someone else\'s account. An account that signs in with BankID can never have Google or Microsoft linked to it (see 3b2).',
  'Bruken av opplysninger fra Google følger': 'Use of information received from Google adheres to the',
  ', inkludert kravene om begrenset bruk (Limited Use).':
    ', including the Limited Use requirements.',
  '3b2. Innlogging med BankID (via Idura)': '3b2. Sign-in with BankID (via Idura)',
  'Pseudonym bruker-ID og navn, aldri fødselsnummer':
    'Pseudonymous user ID and name, never national identity number',
  'Du kan også logge inn med': 'You can also sign in with',
  '. Det går gjennom': '. This goes through',
  ', som er en del av Stø, selskapet som driver BankID, og som behandler innloggingen på våre vegne. Dette er ikke ID-porten, og en BankID-innlogging her gir oss ingen rett til å levere noe til Skatteetaten.':
    ', part of Stø, the company that operates BankID, which processes the sign-in on our behalf. This is not ID-porten, and signing in with BankID here gives us no authority to submit anything to Skatteetaten.',
  'Vi får en': 'We receive a',
  'fast brukeridentifikator': 'persistent user identifier',
  'fra Idura, et pseudonym for deg som ikke er fødselsnummeret, og navnet ditt. Identifikatoren er det eneste vi lagrer om innloggingen. Navnet bruker vi bare når du oppretter en konto med BankID: da blir det navnet på kontoen.':
    'from Idura, a pseudonym for you that is not your national identity number, along with your name. The identifier is the only thing we store about the sign-in. We use your name only when you create an account with BankID, where it becomes the name on the account.',
  'om fødselsnummeret ditt. Vi trenger det ikke for å kjenne deg igjen, og et fødselsnummer skal bare behandles når det er saklig behov for det. Skulle det likevel komme med fra Idura, kaster vi det uten å lagre det.':
    'request your national identity number (fødselsnummer). We do not need it to recognise you, and a national identity number may only be processed when there is an objective need for it. If it were ever included by Idura, we discard it without storing it.',
  'BankID gir ingen e-postadresse. Oppretter du en konto med BankID, skriver du inn adressen selv, og vi sender en lenke som bekrefter at den er din.':
    'BankID does not provide an email address. When you create an account with BankID, you enter your address yourself, and we send a link to verify that it belongs to you.',
  'En BankID kobles til en konto du allerede har bare når du selv gjør det fra':
    'A BankID is linked to an existing account only when you do so yourself from',
  'mens du er logget inn, aldri fordi noen har skrevet inn adressen din.':
    'while signed in, never merely because someone entered your email address.',
  'En konto som logger inn med BankID, logger bare inn med BankID. Det krever BankIDs vilkår. Kobler du BankID til en konto du har, sletter vi passordet (hashen av det) og koblingen til Google eller Microsoft. Bytter du senere til e-post og passord, sletter vi BankID-koblingen og identifikatoren fra Idura når du har valgt passord med lenken vi sender deg.':
    'An account that signs in with BankID signs in exclusively with BankID, as required by BankID\'s terms. If you link BankID to an existing account, we delete the password (its hash) and any Google or Microsoft link. If you later switch to email and password, we delete the BankID link and the Idura identifier once you set a password using the link we send you.',
  '3c. Innloggingsøkter og sikkerhet': '3c. Sign-in sessions and security',
  'IP-adresse, nettleserstreng, tidspunkter og hashet øktnøkkel':
    'IP address, user-agent string, timestamps, and hashed session token',
  'Hver innlogging lager en økt i databasen. Vi lagrer':
    'Each sign-in creates a session in the database. We store',
  'IP-adressen': 'the IP address',
  nettleserstrengen: 'the browser user-agent string',
  'økten ble opprettet fra, samt tidspunkt for opprettelse, sist aktivitet, utløp og eventuell utlogging. Formålet er at du skal kunne kjenne igjen dine egne innlogginger, og at vi skal kunne etterforske et innbrudd. Selve øktnøkkelen lagres bare som hash, så en lekket database inneholder ingen brukbare innloggingsbevis.':
    'from which the session was created, together with creation time, last activity, expiry, and any sign-out time. The purpose is so you can recognise your own sign-ins and we can investigate any unauthorised access. The session token itself is stored only as a hash, so a leaked database contains no usable login credentials.',
  '3d. Regnskapsdataene du legger inn': '3d. Accounting data you enter',
  'Du er behandlingsansvarlig; Myntos er databehandler':
    'You are the data controller; Myntos is the data processor',
  'Bilag, PDF-er, føringer og opplysninger om kunder og leverandører, også navn, organisasjonsnummer og kontaktopplysninger til andre personer, er':
    'Vouchers, PDFs, journal entries, and details about customers and suppliers, including names, organisation numbers, and contact details of other individuals, are',
  ditt: 'your',
  'innhold. Her er du behandlingsansvarlig, og vi er':
    'content. For this data, you are the data controller and we are the',
  databehandler: 'data processor',
  ': vi lagrer og behandler dataene på din instruksjon for å levere tjenesten, og vi bruker dem ikke til noe eget formål, med mindre selskapet har valgt å dele dem med oss (':
    ': we store and process the data on your instructions to deliver the service, and we do not use it for any purpose of our own unless the company has chosen to share it with us (',
  'avsnitt 3d3': 'section 3d3',
  '). Ellers leser vi dem ikke, med ett unntak: hvis du ber om hjelp med en konkret sak, eller det er strengt nødvendig for å rette en feil eller stanse misbruk.':
    '). Otherwise we do not read it, with one exception: if you ask for help with a specific issue, or if it is strictly necessary to fix a bug or stop abuse.',
  '3d2. KI-forslag, Analyse og KI-revisor': '3d2. AI suggestions, Analysis, and AI auditor',
  'Løynd i Norge/EU, Vertex AI i EU for «Ultra», egen backend og av-bryter':
    'Løynd in Norway/EU, Vertex AI in the EU for "Ultra", custom backend, and off switch',
  'Det du gjør i en KI-boks, når du laster opp et bilag eller når du starter «Dyp analyse» eller «KI-revisor», sender tekst eller bilder til':
    'Actions you take in an AI input box, when you upload a voucher, or when you start "Deep analysis" or "AI auditor", send text or images to',
  'når du ber om det. Når noen i selskapet åpner «Analyse» med KI på, leser Myntos i tillegg bilagene i perioden i bakgrunnen gjennom Løynd (se punktene om «Analyse» under). Ingenting bokføres uten at du bekrefter det.':
    'when you request it. When someone in the company opens "Analysis" with AI enabled, Myntos also reads the vouchers for that period in the background through Løynd (see the items on "Analysis" below). Nothing is posted without your confirmation.',
  'Hvor modellen kjører, avhenger av KI-nivået': 'Where the model runs depends on the AI level',
  'du velger under boksen. «Lite» kjører på Løynds egne servere i Norge. «Medium» og «Smart», som krever en':
    'you choose below the input box. "Lite" runs on Løynd\'s own servers in Norway. "Medium" and "Smart", which require an',
  ', er større modeller som Løynd kjører på egne servere i Norge når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler, uten lagring og uten trening. «Ultra», som kun er tilgjengelig i':
    ', are larger models that Løynd runs on its own servers in Norway when available, and otherwise at OVHcloud (AI Endpoints) in France, Løynd\'s sub-processor, with no storage and no training. "Ultra", which is only available on',
  ', kjører Google Gemini på Google Cloud Vertex AI i EU (multiregion':
    ', runs Google Gemini on Google Cloud Vertex AI in the EU (multi-region',
  '), uten modelltrening, uten nettsøk og med kun kortvarig minnebuffer i RAM (':
    '), without model training, without web search, and with only short-lived in-memory caching in RAM (',
  ', aldri skrevet til disk; automatiske misbruksfiltre hos Google kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager). Teksten i digitale PDF-er hentes ut lokalt i Myntos, så KI får bare teksten og ikke selve filen. Bilder (med EXIF-stedsdata fjernet først) og skannede PDF-er leses direkte av KI-nivået du velger. Ingenting forlater EØS.':
    ', never written to disk; automated abuse filters at Google may in exceptional cases retain a flagged request in the EU for up to 90 days). The text of digital PDFs is extracted locally in Myntos, so AI gets only the text and not the file itself. Images (with EXIF location data stripped first) and scanned PDFs are read natively by the AI level you choose. Nothing leaves the EEA.',
  'Egen KI-backend (valgfritt):': 'Custom AI backend (optional):',
  'Tilkoblet selskapse-post for KI (valgfritt):': 'Connected company email for AI (optional):',
  'Tilkoblet selskapse-post for KI (Microsoft 365 / Outlook og IMAP)':
    'Connected company email for AI (Microsoft 365 / Outlook and IMAP)',
  'Kun lesetilgang, direktesøk uten lagring av innboksen i databasen':
    'Read-only live search without syncing your inbox to the database',
  'Valgfritt og styrt av eier eller administrator:':
    'Optional and controlled by owner or administrator:',
  'Kun lesetilgang og ingen synkronisering:': 'Read-only access and zero inbox syncing:',
  'Kortvarig tekstutdrag til valgt KI-modell:': 'Short-lived text excerpts to your chosen AI model:',
  'Krypterte påloggingsdata og rask frakobling:': 'Encrypted credentials and instant disconnect:',
  'En eier eller administrator kan velge å koble selskapet til en egen OpenAI-kompatibel KI-server (eller en egen Løynd-nøkkel) under':
    'An owner or administrator may choose to connect the company to a custom OpenAI-compatible AI server (or their own Løynd key) under',
  '. Da sender Myntos forespørslene (inkludert bilder hvis modellen støtter vision) for de konfigurerte nivåene direkte til adressen selskapet selv har lagt inn, i stedet for Myntos sine KI-planer. Hvis den egne modellen bare støtter tekst, faller bildelesing automatisk tilbake til innebygd Løynd i Norge (med mindre «Lite» også er overstyrt). Nøkler og ekstra headere lagres kryptert hos Myntos, og selskapet er selv behandlingsansvarlig for endepunktet det kobler til (inkludert eventuell behandling utenfor EØS).':
    '. Myntos then sends requests (including images if the model supports vision) for the configured levels directly to the URL entered by the company instead of using Myntos AI plans. If the custom model is text-only, image reading automatically falls back to built-in Løynd in Norway (unless "Lite" is also overridden). Keys and extra headers are stored encrypted at Myntos, and the company itself acts as data controller for the endpoint it connects to (including any processing outside the EEA).',
  'Når du laster opp et bilag:': 'When you upload a voucher:',
  'digitale PDF-er leses lokalt i Myntos først.': 'digital PDFs are read locally in Myntos first.',
  'Bilder (uten EXIF-stedsdata) og skannede PDF-er leses direkte av valgt KI-modell':
    'Images (stripped of EXIF location data) and scanned PDFs are read directly by the chosen AI model',
  'på nivået du har valgt («Lite» i Norge, «Medium»/«Smart» i Norge/EU eller «Ultra» i EU). Ingenting lagres på disk hos KI-leverandørene.':
    'at the level you chose ("Lite" in Norway, "Medium"/"Smart" in Norway/EU, or "Ultra" in the EU). Nothing is written to disk by the AI providers.',
  'Deretter to spørsmål om teksten': 'Then two prompts about the text',
  ', om de første 2000 tegnene av hvert dokument og høyst 28 000 tegn i alt, sammen med filenes navn og titler: hvilken kategori i kontantstrømregisteret passer, og hva står det på bilaget der vår egen lesning kom tom tilbake? Kategorien svarer modellen med ett tall fra en fast liste. Det andre svaret er fem linjer: dato, valuta, selger, en kort setning om hva som ble kjøpt, og eventuelt ett spørsmål tilbake til deg om noe dokumentene ikke svarer på. Datoen og selgernavnet må være avskrevet ordrett fra selve dokumentet, ellers kastes de, og datoen leses uansett av oss. Beløp kommer aldri fra modellen.':
    ', covering the first 2,000 characters of each document and at most 28,000 characters in total, along with file names and titles: which category in the cash-flow register fits, and what appears on the document where our own parser returned empty? For the category, the model responds with a single number from a fixed list. The second reply has five lines: date, currency, seller, a short sentence describing what was purchased, and optionally one follow-up question for you about something the documents do not answer. The date and seller name must be copied verbatim from the document itself or they are discarded, and we parse the date ourselves regardless. Amounts never come from the model.',
  'Med spørsmålene følger noen opplysninger om selskapet:':
    'Included with the prompts is limited company information:',
  'navn og organisasjonsnummer, vedtektsfestet formål og registrert aktivitet slik de står i Enhetsregisteret, næringskoden, og om selskapet er registrert i Merverdiavgiftsregisteret, samt om du har valgt penger inn eller penger ut i skjemaet. Opplysningene om selskapet er offentlige og allerede hentet fra Brønnøysundregistrene. De følger med fordi modellen trenger å skille ditt eget selskap fra motparten, og fordi det samme bilaget hører til ulike kontoer i ulike virksomheter.':
    'name and organisation number, articles-of-association purpose and registered activity as listed in Enhetsregisteret, NACE industry code, whether the company is registered in the VAT Register, and whether you chose money in or money out in the form. This company information is public and already fetched from Brønnøysundregistrene. It is included so the model can tell your company apart from the counterparty, and because the same voucher maps to different accounts in different businesses.',
  'Og beskrivelsen, hvis du skriver eller retter den':
    'And the description, if you write or edit it',
  ', inntil 255 tegn. Modellen foreslår en, og skriver du noe annet, får modellen setningen din, slik at resten av skjemaet kan fylles ut fra det du vet. Merk forskjellen fra alt annet på denne listen: beskrivelsen er teksten på bilaget i hovedboken, så den':
    ', up to 255 characters. The model suggests one, and if you write something else, the model receives your sentence so the rest of the form can be filled in based on what you know. Note the difference from everything else on this list: the description becomes the voucher text in the general ledger, so it is',
  'lagres og bokføres': 'stored and posted',
  '. Den kan likevel ikke fylle ut et felt på egen hånd: navn, datoer og valuta godtar vi bare når de står i selve dokumentet, og det du skriver er ikke dokumentet. Skriv ikke personopplysninger der du ikke trenger det.':
    '. Even so, it cannot fill in a field on its own: we accept names, dates, and currencies only when they appear in the document itself, and what you type is not the document. Do not include personal data where it is not needed.',
  'Og svarene dine': 'And your answers',
  ', når vi spør om noe bilaget ikke svarer på: spørsmålet og svaret, enten du trykket på et svar eller skrev det. Svaret sendes som en oppfølging av de to spørsmålene over, som sendes på nytt ordrett sammen med modellens svar på dem, slik at modellen ser hva den spurte om og bilaget ikke må leses en gang til. Svarene lagres ikke. For at det skal gå, holder Myntos teksten fra bilaget og det modellen ble spurt om i minnet på serveren mens du svarer, i høyst ti minutter etter at du sist svarte, aldri på disk og aldri for andre enn deg.':
    ', when we ask about something the voucher does not answer: the question and your answer, whether you clicked an option or typed it. Your answer is sent as a follow-up to the two prompts above, which are resent verbatim alongside the model\'s replies so the model sees what it asked and the voucher does not have to be read again. Answers are not stored. To make this work, Myntos holds the voucher text and the prompts in server memory while you answer, for at most ten minutes after your last reply, never on disk and never accessible to anyone else.',
  'Når du legger et bilde i en KI-boks': 'When you attach an image in an AI box',
  '(«Legg ved bilde»): digitale PDF-er leses lokalt i Myntos, mens bilder (uten EXIF-stedsdata) og skannede PDF-er leses av valgt KI-nivå, som gir teksten tilbake i boksen. Ingenting av det lagres hos KI-leverandøren eller hos oss, og teksten går ingen andre steder før du selv trykker på knappen i boksen.':
    '("Attach image"): digital PDFs are read locally in Myntos, while EXIF-stripped images and scanned PDFs are read by the chosen AI level, which returns the text to the box. None of it is stored by the AI provider or by us, and the text goes nowhere else until you click the button in the box yourself.',
  'Når du ber om fakturalinjer:': 'When you request invoice lines:',
  'beskrivelsen du selv skrev i boksen, inntil 800 tegn. Modellen stiller den opp som linjer. Verken kjøperens navn, organisasjonsnummer eller adresse følger med, og modellen regner ikke ut noe: summene beregnes hos oss.':
    'the description you typed in the box, up to 800 characters. The model structures it into line items. Neither the buyer\'s name, organisation number, nor address is included, and the model performs no calculations: totals are calculated by us.',
  'Når noen i selskapet åpner «Analyse»:': 'When someone in the company opens "Analysis":',
  'bilagene i perioden (og sammenligningsperioden året før) som ikke er lest fra før, sendes i bakgrunnen for å finne ut hva hver inntekt og kostnad gjaldt. Det som sendes, er dato, beløp, konto, beskrivelse, linjetekst, eventuell tekst fra «Beskriv bilaget», motpartens navn der bilaget har en, og de samme offentlige opplysningene om selskapet fra Enhetsregisteret. Motpartsnavn og bilagstekster kan inneholde personopplysninger, for eksempel navnet på en privatperson eller et enkeltpersonforetak. Lesingen kjører alltid på nivået «Lite»: på Løynds egne servere i Norge, uten lagring og uten trening hos Løynd, eller på selskapets egen KI-backend hvis en er koblet til «Lite». For å slippe å spørre om det samme bilaget på nytt, lagrer Myntos et kort sammendrag og merker per bilag i vår egen database i EØS. Dette brukes bare til selskapets egen analyse, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'vouchers in the period (and the comparison period from the previous year) that have not yet been read are sent in the background to determine what each item of revenue and expense relates to. What is sent is date, amount, account, description, line text, any text from "Describe the voucher", the counterparty\'s name where present, and the same public company information from Enhetsregisteret. Counterparty names and voucher texts may contain personal data, such as the name of a private individual or sole proprietorship. This reading always runs on the "Lite" level: on Løynd\'s own servers in Norway, with no storage and no training at Løynd, or on the company\'s own AI backend if one is connected to "Lite". To avoid querying the same voucher repeatedly, Myntos stores a short summary and tags per voucher in our own database in the EEA. This is used solely for the company\'s own analysis, is not data sharing, and is deleted with the company (see section 8).',
  'Dokumentene på bilagene leses en gang:': 'The documents on the vouchers are read once:',
  'for at det skal gå an å spørre om varer og beløp på kvitteringer og fakturaer, leses også PDF-ene og bildene på bilagene når KI er på og noen åpner eller søker i «Analyse», eller spør KI-chat om kjøp eller salg. Teksten, varelinjene, håndskrift og stempler lagres i vår egen database i EØS, sammen med hvor sikker lesingen er, hvilket KI-nivå som leste, og hvem som eventuelt har bekreftet den. Da slipper dokumentet å leses på nytt. Det som står på et dokument, kan inneholde personopplysninger. Bakgrunnslesingen kjører på «Lite», på samme måte som punktet over beskriver. Ber noen om at et dokument leses på nytt på et høyere nivå, sendes dokumentet til det nivået. Det lagrede brukes bare til selskapets egen analyse, KI-chat og KI-revisor, og er ikke datadeling. En administrator kan slette alt når som helst med «Slett KI-analysene» nederst på «Analyse», og det slettes sammen med selskapet (se avsnitt 8).':
    'so that you can ask about items and amounts on receipts and invoices, the PDFs and images on the vouchers are read too when AI is on and someone opens or searches in "Analysis", or asks AI chat about purchases or sales. The text, the items, handwriting and stamps are stored in our own database in the EEA, together with how certain the reading is, which AI level read it, and who has confirmed it, if anyone. The document then does not have to be read again. What is on a document may contain personal data. Background reading runs on "Lite", in the same way as the point above describes. If someone asks for a document to be read again at a higher level, the document is sent to that level. What is stored is used solely for the company\'s own analysis, AI chat and AI auditor, and is not data sharing. An administrator can delete all of it at any time with "Delete AI analyses" at the bottom of "Analysis", and it is deleted with the company (see section 8).',
  'Når noen starter «Dyp analyse» på «Analyse»:':
    'When someone starts "Deep analysis" on "Analysis":',
  'først leses eventuelle uleste bilag i perioden (og sammenligningsperioden) på «Lite» slik punktet over beskriver. Deretter sendes et sammenstilt sammendrag for perioden: offentlige opplysninger om selskapet fra Enhetsregisteret, nøkkeltall, månedsrekker, fordelinger per kontogruppe og hva bilagene gjelder, de ti største motpartene på hver side, faste kostnader, prosjektene med ført tid, temaene selskapet har laget selv, og sammendrag av de femten største bilagene (aldri selve PDF-ene eller bildene). Motpartsnavn og bilagssammendrag kan inneholde personopplysninger. Selve analysen kjører på KI-nivået som er valgt («Lite» i Norge, «Medium» eller «Smart» via Løynd og eventuelt OVHcloud i Frankrike, eller «Ultra» via Google Cloud Vertex AI i EU på KI Pro / KI Ekspert), uten modelltrening. Den ferdige rapporten lagres i vår egen database i EØS så samme uendrede periode og nivå ikke må spørres på nytt. Rapporten brukes bare i selskapet, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'first, any unread vouchers in the period (and comparison period) are read on "Lite" as described above. Then an aggregated summary for the period is sent: public company information from Enhetsregisteret, key figures, monthly series, breakdowns by account group and voucher topic, the ten largest counterparties on each side, recurring expenses, projects with logged hours, the topics the company has made itself, and summaries of the fifteen largest vouchers (never the PDFs or images themselves). Counterparty names and voucher summaries may contain personal data. The analysis itself runs on the selected AI level ("Lite" in Norway, "Medium" or "Smart" via Løynd and optionally OVHcloud in France, or "Ultra" via Google Cloud Vertex AI in the EU on AI Pro / AI Expert), without model training. The finished report is stored in our own database in the EEA so the same unchanged period and level do not need to be re-run. The report is used solely within the company, is not data sharing, and is deleted with the company (see section 8).',
  'Når noen starter «KI-revisor» på «Analyse»:': 'When someone starts "AI auditor" on "Analysis":',
  'eventuelle uleste bilag i perioden leses først på «Lite» slik punktet over beskriver. Deretter kjører Myntos faste regnskapskontroller og sender det sammenstilte sammendraget for perioden sammen med kontrollfunnene og det som er lagret fra dokumentene på bilagene funnene gjelder (aldri selve PDF-ene eller bildene) på valgt KI-nivå, uten modelltrening. Kontrollfunnene kan inneholde saldoer og bevegelser fra banken, både fra en tilkoblet bank og fra kontoutskrifter dere har lastet opp. Funn som noen i selskapet markerer som «Dette er riktig» (med eventuell valgfri merknad), lagres i vår egen database i EØS så de holdes utenfor senere kjøringer. Rapporten og avvisningene brukes bare i selskapet, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'any unread vouchers in the period are first read on "Lite" as described above. Myntos then runs deterministic accounting checks and sends the aggregated period summary along with the check findings and what is stored from the documents on the vouchers they concern (never the PDFs or images themselves) at the selected AI level, without model training. The check findings may contain balances and transactions from the bank, both from a connected bank and from bank statements you have uploaded. Findings marked by someone in the company as "This is correct" (with an optional note) are stored in our own database in the EEA so they are excluded from future runs. The report and dismissals are used solely within the company, are not data sharing, and are deleted with the company (see section 8).',
  'Felles begrensninger og kontroll:': 'Common safeguards and controls:',
  'Ingen andre data følger med: ikke resten av hovedboken, ikke hele partsregisteret, ikke kontoen din.':
    'No other data is included: not the rest of the general ledger, not the full counterparty register, not your user account.',
  'Løynd lagrer ikke det som sendes inn; på «Ultra» brukes kun kortvarig minnebuffer i RAM (EPHEMERAL, aldri lagret på disk) hos Google Cloud Vertex AI i EU. Bilagene dine trener ingen modell, og ingenting av det blir til et søk på nettet.':
    'Løynd does not store anything submitted; on "Ultra", only short-lived in-memory caching in RAM (EPHEMERAL, never written to disk) is used at Google Cloud Vertex AI in the EU. Your vouchers never train any model, and none of it turns into a web search.',
  'Laster du opp et bilde eller en skannet PDF, er det valgt KI-modell som leser den. Det er en modellavlesning og ikke en fast tekstfil: modellen kan lese feil, og derfor står tallene i skjemaet til kontroll hos deg som alle andre forslag. Får vi ikke lest et vedlegg, sier vi hvilken fil det gjaldt og skjemaet fylles ut for hånd.':
    'When you upload an image or a scanned PDF, the chosen AI model reads it. It is a model reading rather than a fixed text file: the model can misread, which is why the values appear in the form for your review just like any other suggestion. If we cannot read an attachment, we tell you which file it was and you fill in the form manually.',
  'Er bilaget i utenlandsk valuta, slår vi opp dagskursen hos Norges Bank for å foreslå beløpet i kroner. Det eneste som sendes dit, er valutakoden og datoen: ingenting om deg, selskapet eller bilaget.':
    'If the voucher is in a foreign currency, we look up the daily exchange rate from Norges Bank to suggest the amount in NOK. The only data sent there is the currency code and the date: nothing about you, the company, or the voucher.',
  'Du kan slå det helt av.': 'You can turn it off completely.',
  'Bryteren står per selskap under': 'The toggle is per company under',
  '. Er den av, forlater ingen dokumenter eller bilagsopplysninger programmet, heller ikke til KI-chat, tekstuthenting, «Analyse», «KI-revisor» eller setningen du skrev. Lesing av bilag, «Dyp analyse» og «KI-revisor» stopper, «Dyp analyse», «KI-revisor» og KI-chat kan ikke brukes, og det som eventuelt ble lest tidligere brukes ikke så lenge KI er av. Skjemaene fylles da ut av vår egen lesing av PDF-en, og bilder kan ikke leses. De lagres som bilag som før.':
    '. When switched off, no documents or voucher data leave the application, not for AI chat, text extraction, "Analysis", "AI auditor", or any description you typed. Voucher reading, "Deep analysis", and "AI auditor" stop, "Deep analysis", "AI auditor", and AI chat cannot be used, and anything read previously is not used while AI is off. Forms are then prefilled using our own local PDF parser, and images cannot be read (they are still saved as voucher attachments as before).',
  'Kjører du Myntos selv uten API-nøkkel, skjer dette ikke i det hele tatt. Hele funksjonen er beskrevet på':
    'If you self-host Myntos without an API key, none of this happens at all. The full feature is described on',
  'siden om KI': 'the AI overview page',
  '3d3. Deling for å gjøre Myntos bedre': '3d3. Sharing to improve Myntos',
  'Valgfritt per selskap (standard er ingenting); se /datadeling/':
    'Optional per company (default is nothing); see /datadeling/',
  'Under Innstillinger kan en eier eller administrator i selskapet velge å dele data med oss, så vi kan gjøre Myntos bedre. Standard er':
    'Under Settings, a company owner or administrator can choose to share data with us to help improve Myntos. The default is',
  ', og så lenge valget står der, gjelder avsnitt 3d fullt ut. Hva hvert nivå deler, står på':
    ', and as long as it stays there, section 3d applies in full. What each level shares is explained on',
  'siden om datadeling': 'the data sharing page',
  '. Myntos samler ikke inn noe av dette ennå.': '. Myntos does not collect any of this yet.',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Feil på serveren er ikke en del av dette: de lagres for alle, uansett valg, og uten noe fra regnskapet (avsnitt 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Server errors are not part of this: they are logged for everyone regardless of setting, and without any accounting data (section 8).',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Tekniske feil på serveren og i nettleseren er ikke en del av dette: de lagres for alle, uansett valg, og uten noe fra regnskapet (avsnitt 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Technical errors on the server and in the browser are not part of this: they are logged for everyone regardless of setting, and without any accounting data (section 8).',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Tekniske feil på serveren og i nettleseren, samt anonyme og maskerte KI-spørsmål (uten kobling til selskap eller bruker, lagret i 30 dager), er ikke en del av dette: de lagres uansett valg, og uten regnskapstall eller identifiserende opplysninger (avsnitt 3d4 og 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Technical errors on the server and in the browser, as well as anonymous redacted AI questions (with no link to any company or user, retained for 30 days), are not part of this: they are logged regardless of setting, without accounting figures or identifying details (sections 3d4 and 8).',
  '«Alt, også bilag» er ikke anonymisert.': '"Everything, including vouchers" is not anonymised.',
  'Da bruker vi bilagene, teksten vi leste av dem og føringen slik den ble gjort, også navn og andre opplysninger om kunder, leverandører og ansatte, til å teste at Myntos leser bilag riktig. For den bruken er vi behandlingsansvarlige. Det leses bare av dem som lager Myntos, lagres i EØS, brukes ikke til å trene noen modell og deles ikke med noen. Det gjelder fra den dagen valget lagres, og det slettes når selskapet velger et lavere nivå eller slettes fra Myntos. Vi lagrer hvem som gjorde valget, og når.':
    'At that level we use the vouchers, the text extracted from them, and the resulting entries, including names and other details about customers, suppliers, and employees, to test that Myntos parses vouchers accurately. For that use, we are the data controller. It is read only by the people building Myntos, stored in the EEA, never used to train any model, and never shared with anyone else. It applies from the date the setting is saved, and is deleted when the company chooses a lower level or is deleted from Myntos. We record who made the choice and when.',
  '3d4. KI-chat, KI-planer og fakturering': '3d4. AI chat, AI plans, and billing',
  'Lagrede samtaler per selskap, månedlig EHF/PDF-faktura og kvote':
    'Saved conversations per company, monthly EHF/PDF invoicing, and quota',
  'Når du bruker KI-chat på': 'When you use AI chat on',
  ', sender Myntos et sammendrag av selskapets tall (resultatregnskap, balanse, banksaldoer, utestående fakturaer, frister og relevante bokførte bilag for spørsmålet) til valgt KI-nivå i Norge/EU (Løynd for «Lite», «Medium» og «Smart»; Google Cloud Vertex AI i EU for «Ultra» på KI Pro og KI Ekspert), uten modelltrening og uten lagring på disk. Samtaletrådene lagres per selskap i databasen vår i EØS slik at du kan lese dem igjen senere, og slettes når du sletter samtalen eller når selskapet slettes.':
    ', Myntos sends a summary of the company\'s figures (income statement, balance sheet, bank balances, unpaid invoices, deadlines, and relevant posted vouchers for the question) to the selected AI level in Norway/EU (Løynd for "Lite", "Medium", and "Smart"; Google Cloud Vertex AI in the EU for "Ultra" on AI Pro and AI Expert), without model training and without disk storage. Conversation threads are stored per company in our database in the EEA so you can read them again later, and are deleted when you delete the conversation or when the company is deleted.',
  'Tall fra Skatteetaten:': 'Figures from Skatteetaten:',
  'Spør noen i selskapet KI-en om krav, betalinger, tilgodebeløp eller frister hos Skatteetaten, kan den hente dem der og da, hvis selskapet har godkjent tilgangen i Altinn. I et enkeltpersonforetak kan det også gjelde krav mot innehaveren. Tallene sendes bare til det innebygde KI-nivået du har valgt, og bare for å svare på spørsmålet. Svaret lagres i samtalen, men aldri i den anonyme loggen under. Bruker selskapet sin egen KI-modell, henter KI-en ikke disse tallene.':
    'If somebody in the company asks the AI about claims, payments, credit balances or deadlines at Skatteetaten (the Norwegian Tax Administration), it can fetch them there and then, if the company has approved the access in Altinn. In a sole proprietorship this may also include claims on the owner. The figures are sent only to the built-in AI level you have chosen, and only to answer the question. The answer is saved in the conversation, but never in the anonymous log below. If the company uses its own AI model, the AI does not fetch these figures.',
  'For å forstå hva brukere faktisk lurer på og gjøre KI-en og funksjonene i Myntos bedre, lagrer vi spørsmål som stilles i KI-flatene (forsiden, KI-chat, hjelpevinduet, faktura, bilag, timelister og ansattportalen) og i spørsmålsfeltet på «Analyse» i en egen, anonym logg. Før et spørsmål lagres, maskerer vi automatisk selskapsnavn, brukernavn, motpartsnavn, e-postadresser, organisasjonsnumre, fødselsnumre, kontonumre/IBAN, telefonnumre, eksterne nettadresser og pengebeløp. Tabellen har ingen kolonne for selskap, bruker, IP-adresse eller tråd-ID, leses kun av den som drifter Myntos, trener ingen modeller og slettes automatisk etter 30 dager.':
    'To understand what users actually ask and improve Myntos\'s AI and features, we store questions typed into our AI surfaces (the front page, AI chat, the help drawer, invoicing, vouchers, timesheets, and the employee portal) and in the question field on "Analysis" in a separate, anonymous log. Before a question is stored, we automatically redact company names, user names, counterparty names, email addresses, organisation numbers, national identity numbers, bank account numbers/IBANs, phone numbers, external URLs, and monetary amounts. The table has no column for company, user, IP address, or thread ID, is read only by the Myntos operator, never trains any model, and is deleted automatically after 30 days.',
  'Når KI arbeider i bakgrunnen for «Analyse» (merker bilag, leser dokumenter eller lager «Dyp analyse» og «KI-revisor»), fører vi også en teknisk logg, så vi kan finne feilen hvis noe stopper. Den viser hvilket steg arbeidet var på, hvor lang tid det tok, hvilken modell som svarte, eventuell feilkode og dokumentets interne nummer. Loggen er knyttet til selskapets kjøring, men inneholder aldri noe av det som står i bilag, dokumenter eller svar. Den leses kun av den som drifter Myntos og slettes automatisk etter 30 dager, og med en gang hvis en administrator sletter KI-analysene.':
    'When AI works in the background for "Analysis" (tagging vouchers, reading documents, or producing "Deep analysis" and "AI auditor"), we also keep a technical log, so we can find the fault if something stops. It shows which step the work was at, how long it took, which model answered, any error code, and the document\'s internal number. The log is tied to the company\'s run, but never contains anything from vouchers, documents, or answers. It is read only by the Myntos operator and is deleted automatically after 30 days, and immediately if an administrator deletes the AI analyses.',
  'Velger en eier en KI-plan på': 'When an owner selects an AI plan on',
  ', aktiveres et månedlig abonnement som faktureres fra Lindeman Technologies AS. Fakturaen utstedes etter bokføringsforskriften § 5-1 og sendes som EHF over Peppol (via Ademico) når selskapet kan motta EHF, samt som PDF til den oppgitte faktura-e-postadressen (og kan lastes ned i Myntos). Dette er Lindeman Technologies AS sin egen salgsfaktura, ikke regnskapsdata fra selskapets bøker. Dersom en installasjon tilbyr engangskjøp med kort via Mollie, får Mollie bare beløpet, planens navn og en tilfeldig referanse, og kortopplysningene behandles direkte av Mollie som egen behandlingsansvarlig.':
    ', a monthly subscription is activated and invoiced by Lindeman Technologies AS. The invoice is issued in accordance with the Norwegian Bookkeeping Regulation (bokføringsforskriften) § 5-1 and sent as EHF over Peppol (via Ademico) when the company can receive EHF, as well as by PDF to the billing email address provided (and available for download in Myntos). This is Lindeman Technologies AS\'s own sales invoice, not accounting data from the company\'s books. If an installation offers one-off card purchases via Mollie, Mollie receives only the amount, plan name, and a random reference, and card details are processed directly by Mollie as an independent data controller.',
  'Hos oss lagres hvilket selskap og hvilken plan abonnementet gjelder, prisen, start- og sluttdato for perioden, hvem som aktiverte eller sa opp, fakturahistorikk og samlet ukentlig forbruk på betalte nivåer.':
    'We store which company and plan the subscription applies to, the price, start and end dates for the period, who activated or cancelled it, invoice history, and aggregate weekly usage on paid levels.',
  '3e. Invitasjoner og e-postlenker': '3e. Invitations and email links',
  'Hashede engangslenker for invitasjon, bekreftelse og nytt passord':
    'Hashed one-time links for invitations, email verification, and password resets',
  'Inviterer du en kollega, lagrer vi e-postadressen invitasjonen er sendt til, rollen den gir, hvem som sendte den og når den ble tatt i bruk. Invitasjonslenken lagres bare som hash og utløper etter sju dager.':
    'When you invite a colleague, we store the email address the invitation was sent to, the role it grants, who sent it, and when it was accepted. The invitation link is stored only as a hash and expires after seven days.',
  'Vi sender selve invitasjonen som e-post til adressen du oppgir. Meldingen inneholder navnet ditt, navnet på selskapet, rollen og lenken. Har du bekreftet e-postadressen din, er svaradressen din, slik at den som lurer på om invitasjonen er ekte kan svare deg. E-posten går gjennom e-posttjeneren denne installasjonen er satt opp med; kjører du Myntos selv uten en slik tjener, sendes ingenting, og du får lenken til å sende selv.':
    'We send the invitation itself by email to the address you enter. The message contains your name, the company name, the role, and the link. If you have verified your email address, your address is set as the reply-to address so anyone unsure whether the invitation is genuine can reply to you. Emails go through the mail server configured for this installation; if you self-host Myntos without one, nothing is sent and you receive the link to share yourself.',
  'Når du oppretter en konto med passord, sender vi en lenke som bekrefter at e-postadressen er din, og ber du om nytt passord, sender vi en lenke som setter det. Begge lenkene lagres bare som hash, virker bare en gang, og går ut av seg selv: bekreftelsen etter to døgn, passordlenken etter en halvtime. Logger kontoen inn med BankID, får du i stedet en e-post om det, uten lenke, og ber du om å bytte fra BankID til e-post, sender vi en lenke som setter passordet. Den lagres og går ut som passordlenken. E-postene har ingen sporingspiksler og ingen lenker som går via oss eller andre.':
    'When you create an account with a password, we send a link to confirm that the email address is yours, and when you request a password reset, we send a link to set a new password. Both links are stored only as hashes, work only once, and expire automatically: confirmation after 48 hours, password reset after 30 minutes. If the account signs in with BankID, you instead receive an informational email without a link, and if you request to switch from BankID to email, we send a link to set your password (stored and expiring like a password reset link). Our emails contain no tracking pixels and no click-tracking redirects.',
  '3e2. Nøkler for KI-agenter og API': '3e2. Keys for AI agents and API',
  'Din egen assistent henter data selv; nøkler lagres kun som hash':
    'Your own assistant fetches data itself; keys are stored only as hashes',
  'Et selskap kan slå på nøkler under Innstillinger for selskapet → Tilgang. Da kan hver person med tilgang til regnskapet lage en nøkkel som lar en KI-assistent, for eksempel ChatGPT, Claude eller en modell dere kjører selv, eller et program dere har laget, lese og føre i regnskapet med den personens tilgang. Det er av til en eier eller administrator har slått det på.':
    'A company can enable keys under Company settings → Access. Once enabled, anyone with access to the books can create a key that lets an AI assistant, such as ChatGPT, Claude, or a model you host yourself, or software you built read and post entries using that person\'s permissions. This is off until an owner or administrator turns it on.',
  'Her er det': 'Here it is',
  'dere som henter, ikke vi som sender': 'you fetching the data, not us sending it',
  '. Myntos sender ingenting til leverandøren av modellen; assistenten henter det den ber om, og modellen dere har valgt avgjør hvor opplysningene havner. En modell dere kjører selv holder dem hos dere. Bruker dere en leverandør som OpenAI eller Anthropic, kan opplysningene havne utenfor EØS. Regnskapet kan inneholde personopplysninger om kunder, leverandører og ansatte, og for det assistenten henter, er selskapet behandlingsansvarlig på samme måte som når dere eksporterer regnskapet selv. Myntos sjekker ikke hvilken modell som brukes. Dette er ikke en del av KI-forslagene i avsnitt 3d2, som bare går til Løynd.':
    '. Myntos sends nothing to the model provider; your assistant fetches what it asks for, and the model you chose determines where the information goes. A self-hosted model keeps it with you. If you use a provider such as OpenAI or Anthropic, the data may leave the EEA. The books may contain personal data about customers, suppliers, and employees, and for anything your assistant retrieves, the company is the data controller in the same way as when you export the books yourself. Myntos does not inspect which model is used. This is separate from the AI suggestions in section 3d2, which only go to Løynd.',
  'Om hver nøkkel lagrer vi navnet den fikk, hvem som laget den, hva den kan, når den ble laget, tatt i bruk, sist brukt og stoppet, og navnet på programmet som brukte den, slik det oppgir seg selv. Selve nøklene lagres bare som hash. Bilag ført med en nøkkel får nøkkelens navn ved siden av navnet ditt, fordi det er en del av regnskapets opplysning om hvem som registrerte føringen. Du får en e-post når du lager en nøkkel, når en agent tar den i bruk, og hvis vi stopper den fordi den ser ut til å være misbrukt.':
    'For each key we store the name it was given, who created it, its permissions, when it was created, activated, last used, and revoked, and the self-reported name of the client application that used it. The keys themselves are stored only as hashes. Vouchers posted via a key record the key\'s name alongside your name, as part of the audit trail of who recorded each entry. You receive an email when you create a key, when an agent first uses it, and if we revoke it because it appears compromised.',
  '3e3. Tilbakemeldinger': '3e3. Feedback',
  'Anonyme som standard; ingen konto, IP eller nettleser lagres':
    'Anonymous by default; no account, IP, or browser stored',
  'Alle kan sende oss en feil, en forbedring eller et ønske fra tilbakemeldingsknappen på nettstedet og portalene, på':
    'Anyone can report a bug, suggest an improvement, or submit a request via the feedback button on the site and portals, on',
  ', eller med en KI-agent gjennom API-et. Vi lagrer teksten, typen du valgte, siden du skrev inn, tidspunktet, om avsenderen sa at den var en person eller en KI-agent, og eventuelt e-postadresse og ett frivillig skjermbilde bare hvis du selv legger det ved. Vi lagrer':
    ', or with an AI agent via the API. We store the text, the category you selected, the page you entered, the timestamp, whether the sender indicated they were a person or an AI agent, and optionally an email address and one voluntary screenshot only if you choose to include them. We do',
  'ikke automatisk hvem som sendte den': 'not automatically store who sent it',
  ': ikke kontoen, selv om du er logget inn, ikke selskapet, ikke IP-adressen og ikke nettleseren. Forespørselen skrives heller ikke i serverens logg.':
    ': not your account even if you are signed in, not the company, not your IP address, and not your browser. The request is not written to the server\'s access log either.',
  'Skjermbilder rekomprimeres slik at EXIF- og GPS-metadata fjernes, lagres kryptert i EØS og sendes aldri videre på e-post. Uten e-postadresse kan vi ikke finne en tilbakemelding igjen for deg. Lenken du får har en referanse (lagret bare som hash) som lar deg se svaret vårt og trekke tilbakemeldingen tilbake, som sletter den sammen med eventuell e-postadresse og skjermbilde. Bare den som drifter Myntos leser innholdet, e-postadressen sendes ikke i varsler, og tilbakemeldinger vises aldri offentlig.':
    'Screenshots are re-encoded so EXIF and GPS metadata are stripped, stored encrypted in the EEA, and never forwarded by email. Without an email address, we cannot look up a feedback submission for you. The link you receive contains a reference (stored only as a hash) that lets you view our reply and withdraw the feedback, deleting it along with any email address and screenshot. Only the operator of Myntos reads the contents, the email address is never sent in notifications, and feedback is never displayed publicly.',
  'Skriver du andre personopplysninger i teksten, eller tar med regnskapsdata i et skjermbilde uten å sladde, lagres det som en del av tilbakemeldingen. Derfor ber skjemaet deg la være og lar deg sladde rett i bildet før du sender.':
    'If you include other personal data in the text, or include accounting data in a screenshot without redacting it, it will be stored as part of the feedback. That is why the form asks you not to and lets you redact directly on the image before sending.',
  '3f. Innlevering til Skatteetaten (ID-porten & Altinn)':
    '3f. Filing to Skatteetaten (ID-porten & Altinn)',
  'Innsending på din egen ID-porten; sendt melding og svar arkiveres':
    'Submitted with your own ID-porten login; sent filing and response are archived',
  'Innlevering skjer med din egen pålogging via': 'Filing takes place using your own login via',
  ', og innholdet i meldingen går til Skatteetaten og Altinn, som selv er behandlingsansvarlige for det de mottar. Vi ber aldri om, og lagrer aldri, passordet ditt til ID-porten eller BankID.':
    ', and the contents of the filing go to Skatteetaten and Altinn, which are independent data controllers for what they receive. We never ask for, and never store, your ID-porten or BankID password.',
  'Med selskapets regnskap lagrer vi det som ble kontrollert og sendt (mva-meldingen eller skattemeldingen med næringsspesifikasjonen), Skatteetatens svar, og hvem som sendte, med navnet ID-porten oppga. Fødselsnummeret ditt lagrer vi ikke med innsendingen; Skatteetatens kvittering navngir deg uansett. Dette er selskapets dokumentasjon av at innleveringen skjedde, og blir stående med regnskapet også om kontoen din slettes. Hva som kan sendes herfra i dag, står på':
    'Alongside the company\'s books we store what was validated and submitted (the VAT return or tax return with business specification), Skatteetaten\'s response, and who submitted it using the name reported by ID-porten. We do not store your national identity number with the submission; Skatteetaten\'s receipt names you anyway. This serves as the company\'s proof of filing and stays with the books even if your user account is deleted. What can be submitted today is listed on',
  funksjonssiden: 'the features page',
  '3f2. E-faktura over Peppol (via Ademico)': '3f2. E-invoicing over Peppol (via Ademico)',
  'Sending og valgfritt mottak av EHF i EØS': 'Sending and optional receiving of EHF in the EEA',
  'Når et selskap registreres for e-faktura, sender vi selskapets navn, organisasjonsnummer og forretningsadresse til tilgangspunktet':
    'When a company registers for e-invoicing, we send the company\'s name, organisation number, and business address to the access point',
  ', som frakter fakturaene over Peppol-nettverket. Vi sender ingen e-postadresse eller telefonnummer. Ved oppsett av nytt selskap og aktivering av e-faktura er både sending og mottak av leverandørfakturaer valgt som standard (dersom organisasjonsnummeret ikke allerede mottar e-faktura i et annet regnskapsprogram), og da publiseres selskapets organisasjonsnummer i Peppol-nettverket (ELMA/SMP). En administrator kan velge bort mottak ved oppsett eller slå det av og på når som helst under':
    ', which transports invoices over the Peppol network. We send no email address or phone number. When setting up a new company and activating e-invoicing, both sending and receiving supplier invoices are enabled by default (provided the organisation number does not already receive e-invoices in another accounting program), at which point the company\'s organisation number is published in the Peppol network (ELMA/SMP). An administrator can opt out of receiving during setup or toggle it on and off at any time under',
  'Innstillinger for selskapet → E-faktura': 'Company settings → E-invoicing',
  'Før en faktura til en kunde med organisasjonsnummer utstedes, gjør Myntos et offentlig oppslag i Peppol-nettverket (SML/SMP) med bare kundens organisasjonsnummer for å se om kunden kan ta imot EHF. Når en faktura sendes, går EHF-filen til Ademico og derfra til tilgangspunktet kunden har valgt. Den inneholder det fakturaen inneholder: kundens navn, organisasjonsnummer og adresse, linjene og beløpene, og en referanse hvis du har skrevet inn en. Når mottak er slått på, henter Myntos innkommende leverandørfakturaer fra Ademico og lagrer den opprinnelige EHF-filen sammen med regnskapet i henhold til bokføringsloven § 13. Dersom et selskap selv velger å sende fakturaer, faste fakturaer, tilbud, purringer eller kreditnotaer på e-post til kunden, sendes e-posten med vedlagt PDF via vår EØS-postleverandør':
    'Before issuing an invoice to a customer with an organisation number, Myntos performs a public lookup in the Peppol network (SML/SMP) using only the customer\'s organisation number to check whether they can receive EHF. When an invoice is sent, the EHF file goes to Ademico and onward to the access point chosen by the customer. It contains the contents of the invoice: the customer\'s name, organisation number and address, line items and amounts, and any reference you entered. When receiving is enabled, Myntos fetches incoming supplier invoices from Ademico and stores the original EHF file alongside the books in accordance with the Norwegian Bookkeeping Act (bokføringsloven) § 13. If a company chooses to email invoices, recurring invoices, quotes, payment reminders, or credit notes to the customer, the email and attached PDF are delivered through our EEA email provider',
  'Scaleway SAS': 'Scaleway SAS',
  '(Paris, Frankrike) med selskapets egen e-postadresse som svaradresse.':
    '(Paris, France) with the company\'s own email address as Reply-To.',
  '3f3. Mottak av fakturaer og bilag på e-post (@myntos.no)':
    '3f3. Receiving invoices and vouchers by email (@myntos.no)',
  'Valgfri e-postinnboks lagret i EØS; kan slås av per selskap':
    'Optional email inbox stored in the EEA; can be turned off per company',
  'Hvert selskap får sin egen adresse på': 'Each company gets its own address at',
  '(for eksempel': '(for example',
  ') som kan brukes til å sende PDF-fakturaer og kvitteringsbilder rett inn under':
    ') which can be used to forward PDF invoices and receipt photos directly into',
  '. Vi lagrer avsenderadresse (From, teknisk SMTP-avsender og eventuell Reply-To), emnefelt, et utdrag av ren tekst (aldri HTML), resultatet av SPF-/DKIM-/DMARC-kontroll og selve vedleggene i EØS-lageret vårt (R2 med jurisdiksjon «eu» og PostgreSQL i EØS).':
    '. We store the sender address (From, technical SMTP envelope sender, and any Reply-To), subject line, a plain-text excerpt (never HTML), SPF/DKIM/DMARC verification results, and the attachments themselves in our EEA storage (R2 with "eu" jurisdiction and PostgreSQL in the EEA).',
  'Vanlig e-post over internett (SMTP) og Cloudflare Email Routing gir ikke garanti for at selve e-posttransporten skjer utelukkende i EØS. Hvis selskapet krever ren EØS-transport hele veien for leverandørfakturaer, bør du bruke':
    'Standard internet email (SMTP) and Cloudflare Email Routing do not guarantee that email transit itself occurs exclusively within the EEA. If your company requires strictly EEA-only transit end to end for supplier invoices, you should use',
  'e-faktura (EHF over Peppol)': 'e-invoicing (EHF over Peppol)',
  'eller laste opp bilag direkte i Myntos. En administrator kan når som helst slå av e-postmottak eller begrense innboksen til kun godkjente avsendere under':
    'or upload vouchers directly in Myntos. An administrator can disable email intake or restrict the inbox to approved senders at any time under',
  Opplysninger: 'Data',
  'Opprette og drive kontoen din, og gi deg tilgang til regnskapet':
    'Create and operate your account, and give you access to the books',
  'Navn, e-postadresse, passordhash, medlemskap i organisasjon':
    'Name, email address, password hash, organisation membership',
  'Avtale, GDPR art. 6(1)(b)': 'Contract, GDPR Art. 6(1)(b)',
  'Innlogging med Google eller Microsoft, når du velger det':
    'Sign-in with Google or Microsoft, when you choose it',
  'Brukeridentifikator hos leverandøren, e-postadresse, navn':
    'Provider user identifier, email address, name',
  'Innlogging med BankID, når du velger det': 'Sign-in with BankID, when you choose it',
  'Brukeridentifikator hos Idura (et pseudonym), og navnet ditt når kontoen opprettes med BankID. Ikke fødselsnummer':
    'User identifier at Idura (a pseudonym), and your name when creating an account with BankID. Never national identity number',
  'Holde tjenesten sikker: gjenkjenne dine egne økter, stoppe passordgjetting, etterforske misbruk':
    'Keep the service secure: recognise your own sessions, stop password guessing, investigate abuse',
  'IP-adresse, nettleserstreng, tidspunkt for innlogging og utlogging':
    'IP address, browser user-agent string, sign-in and sign-out timestamps',
  'Berettiget interesse, GDPR art. 6(1)(f)': 'Legitimate interest, GDPR Art. 6(1)(f)',
  'Sende deg nødvendige meldinger om kontoen (invitasjon, verifisering, varsel om sikkerhetshendelse)':
    'Send you essential account messages (invitation, verification, security alerts)',
  'Nøkler for KI-agenter og API, når selskapet har slått dem på':
    'Keys for AI agents and API, when enabled by the company',
  'Nøkkelens navn, hvem som laget den, når og med hvilket program den sist ble brukt':
    'Key name, who created it, when and with which client application it was last used',
  'Lese tilbakemeldinger om feil, forbedringer og ønsker, og svare på dem':
    'Read feedback on bugs, improvements, and feature requests, and reply to them',
  'Teksten, typen, siden, om den kom fra en person eller en KI-agent, og eventuell e-postadresse bare hvis du selv velger å oppgi den for svar. Ellers ikke hvem som sendte den':
    'The message, category, page, whether it came from a person or an AI agent, and an email address only if you choose to provide one for a reply. Otherwise nothing identifying who sent it',
  'Berettiget interesse i å rette feil og gjøre programmet bedre, GDPR art. 6(1)(f)':
    'Legitimate interest in fixing bugs and improving the software, GDPR Art. 6(1)(f)',
  'Forstå hva brukere spør KI-en om, så vi kan forbedre svar og funksjoner':
    'Understand what users ask the AI so we can improve answers and features',
  'Spørsmålet du skrev i en KI-boks etter automatisk maskering av navn (selskap, bruker, kunder/leverandører), e-post, orgnr, fødselsnummer, kontonummer, telefonnummer, eksterne lenker og beløp, samt hvilken KI-flate og hvilket utfall som ble brukt. Ingen kobling til bruker, selskap eller IP-adresse':
    'The question you typed into an AI box after automatic redaction of names (company, user, customers/suppliers), emails, organisation numbers, national ID numbers, bank account numbers, phone numbers, external URLs, and amounts, together with the AI surface and outcome. No link to any user, company, or IP address',
  'Berettiget interesse i å forbedre tjenesten og KI-funksjonene, GDPR art. 6(1)(f). Slettes automatisk etter 30 dager (se avsnitt 3d4 og 8)':
    'Legitimate interest in improving the service and AI features, GDPR Art. 6(1)(f). Deleted automatically after 30 days (see sections 3d4 and 8)',
  'Gjøre Myntos bedre med det selskapet har valgt å dele':
    'Improve Myntos using what the company has chosen to share',
  'På det øverste nivået bilag og føringer, også opplysninger om andre personer, og hvem som valgte nivået. De andre nivåene er anonyme':
    'At the highest level, vouchers and entries, including data about other individuals, and who selected the level. The other levels are anonymous',
  'Berettiget interesse i et program som leser bilag riktig, på selskapets eget valg, GDPR art. 6(1)(f). Se avsnitt 3d3':
    'Legitimate interest in software that parses vouchers accurately, based on the company\'s own opt-in, GDPR Art. 6(1)(f). See section 3d3',
  'Selge og levere en KI-plan': 'Sell and deliver an AI plan',
  'Hvilket selskap og hvilken plan, prisen, abonnementets start- og sluttdato, faktura-e-post og fakturahistorikk, eventuell Mollie-referanse ved engangskjøp, ukentlig forbruk på betalte nivåer, og hvem som aktiverte eller sa opp':
    'Which company and plan, price, subscription start and end dates, billing email and invoice history, any Mollie reference for one-off purchases, weekly usage on paid levels, and who activated or cancelled it',
  'Avtalen om KI-planen, GDPR art. 6(1)(b). Se avsnitt 3d4':
    'AI plan agreement, GDPR Art. 6(1)(b). See section 3d4',
  'Behandle regnskapsdataene du legger inn': 'Process the accounting data you enter',
  'Bilag, føringer, kunder og leverandører': 'Vouchers, entries, customers, and suppliers',
  'Vi er databehandler her, se avsnitt 3d': 'We act as data processor here; see section 3d',
  'Myntos bruker': 'Myntos uses',
  'bare en': 'only one',
  'nødvendig informasjonskapsel:': 'essential cookie:',
  ', som holder deg innlogget. Den er nødvendig for at tjenesten skal virke, settes bare når du logger inn, og er teknisk sikret (HttpOnly, Secure, SameSite). Den inneholder en tilfeldig verdi uten opplysninger om deg. Ingen informasjonskapsler brukes til markedsføring, annonsering eller måling. Derfor er det heller ingen samtykkebanner å klikke bort her.':
    ', which keeps you signed in. It is strictly necessary for the service to function, is set only when you sign in, and is technically secured (HttpOnly, Secure, SameSite). It contains a random value with no personal information about you. No cookies are used for marketing, advertising, or measurement, so there is no cookie consent banner to dismiss here.',
  'I tillegg lagrer nettleseren din noen små verdier lokalt (':
    'In addition, your browser stores a few small values locally (',
  '): valgt lys/mørk visning, et hint om at du er innlogget, navnet ditt og antall selskaper på kontoen, hvilket selskap du sist jobbet i, valgt KI-nivå (':
    '): your chosen light/dark theme, a hint that you are signed in, your name and number of companies on the account, which company you last worked in, your selected AI level (',
  '), valgt periode og sammenligningsvalg på «Analyse» per selskap (':
    '), your selected period and comparison choice on "Analysis" per company (',
  '), og hvilken dag Mynt sist vinket til deg på oversikten (':
    '), and which day Mynt last waved to you on the overview (',
  '). Hintet, navnet og selskapsvalget er kopier av det som allerede sto på skjermen, og finnes bare for at riktig meny og riktig selskapsnavn skal vises før siden er ferdig lastet; de øvrige husker bare valgene dine, og at Mynt har vinket, i denne nettleseren. Verdiene i':
    '). The hint, name, and company selection are copies of what was already on screen and exist solely so the right menu and company name display before the page finishes loading; the remaining values simply remember your preferences, and that Mynt has waved, in this browser. Values in',
  'sendes aldri til oss, og du kan tømme dem ved å slette nettleserdata.':
    'are never sent to us, and you can clear them by clearing your browser data.',
  Vi: 'We',
  'selger ikke': 'do not sell',
  'personopplysninger, og vi deler dem ikke med andre for deres formål. De eneste som behandler data på våre vegne, er leverandørene vi trenger for å drive tjenesten. De har databehandleravtale med oss og ingen rett til å bruke dataene til noe eget.':
    'personal data, and we do not share it with others for their own purposes. The only parties processing data on our behalf are the suppliers required to run the service. They are bound by data processing agreements with us and have no right to use the data for any purpose of their own.',
  'Levering av nettstedet myntos.no, og dokumentlageret (R2) der bilagene ligger':
    'Delivery of the myntos.no website and the document store (R2) holding voucher attachments',
  'Dokumentlageret i EØS, i en R2-bøtte opprettet med jurisdiksjon «eu». Nettstedet leveres fra Cloudflares globale nett':
    'Document storage in the EEA, in an R2 bucket created with "eu" jurisdiction. The website is served from Cloudflare\'s global network',
  'Cloudflare Email Sending og Email Routing': 'Cloudflare Email Sending and Email Routing',
  'Utgående e-post (invitasjoner, verifisering, passordlenker; aldri regnskapsdata) og innkommende e-post til selskapets egen @myntos.no-adresse for bilagsmottak (videresendes direkte til Myntos i Norge og lagres i EØS)':
    'Outgoing email (invitations, verification, password reset links; never accounting data) and incoming email to each company\'s @myntos.no voucher intake address (forwarded directly to Myntos in Norway and stored in the EEA)',
  'Cloudflares globale nett i transit; ikke bundet til EØS. Lagrede vedlegg og metadata ligger utelukkende i EØS (Norge/EU)':
    'Cloudflare\'s global network in transit; not restricted to the EEA. Stored attachments and metadata reside exclusively in the EEA (Norway/EU)',
  'KI-forslag, «Analyse», «KI-revisor» og KI-chat på nivåene «Lite», «Medium» og «Smart»: bilag du laster opp (digitale PDF-er leses lokalt hos Myntos, mens bilder uten EXIF-stedsdata og skannede PDF-er leses direkte av valgt modell), offentlige opplysninger om selskapet fra Enhetsregisteret, en frivillig setning du selv skriver om bilaget, salgsbeskrivelsen du skriver i fakturaskjemaet, bilder du legger i en KI-boks eller KI-chat, bilagsopplysninger fra perioden når noen åpner «Analyse» (dato, beløp, konto, beskrivelse, linjetekst og motpartsnavn, ikke selve bilagsfilene), et sammenstilt sammendrag av periodens tall, fordelinger, største motparter, faste kostnader og sammendrag av de største bilagene når noen starter «Dyp analyse» eller «KI-revisor» (for «KI-revisor» også funn fra våre faste regnskapskontroller), og et sammendrag av regnskapet samt relevante bokførte bilag når noen stiller spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se avsnitt 3d2, 3d4 og /ki/about/':
    'AI suggestions, "Analysis", "AI auditor", and AI chat on "Lite", "Medium", and "Smart": uploaded vouchers (digital PDFs are extracted locally in Myntos, while EXIF-stripped images and scanned PDFs are read directly by the chosen model), public company information from Enhetsregisteret, an optional sentence you write about the voucher, the sales description you write in the invoice form, images you attach in an AI box or AI chat, voucher details for the period when someone opens "Analysis" (date, amount, account, description, line text, and counterparty name, not the files themselves), an aggregated summary of the period\'s figures, breakdowns, top counterparties, recurring expenses, and summaries of the largest vouchers when someone runs "Deep analysis" or "AI auditor" (plus deterministic check findings for "AI auditor"), and an accounting summary with relevant posted vouchers when asking questions in AI chat. Can be turned off completely per company under Settings. See sections 3d2, 3d4, and /ki/about/',
  'EØS, uten lagring. Nivået «Lite» og bakgrunnslesing av bilag for «Analyse» kjører på Løynds egne servere i Norge; «Medium» og «Smart» (inkludert bilder og skannede PDF-er når disse nivåene velges) kjører der når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler':
    'EEA, with no storage. The "Lite" level and background voucher reading for "Analysis" run on Løynd\'s own servers in Norway; "Medium" and "Smart" (including images and scanned PDFs when those levels are chosen) run there when available and otherwise at OVHcloud (AI Endpoints) in France, Løynd\'s sub-processor',
  'Kun når en bruker i et selskap med «KI Pro» eller «KI Ekspert» aktivt velger nivået «Ultra» i KI-chat, bilagsforslag, fakturaforslag, «Dyp analyse» eller «KI-revisor». Mottar tekst, bilder (uten EXIF-stedsdata) og skannede PDF-er ved aktivt «Ultra»-valg (digitale PDF-er leses lokalt hos Myntos), og ingen data for «Lite», «Medium», «Smart» eller bakgrunnslesing på «Analyse»':
    'Only when a user in a company on "AI Pro" or "AI Expert" actively selects the "Ultra" level in AI chat, voucher suggestions, invoice suggestions, "Deep analysis", or "AI auditor". Receives text, EXIF-stripped images, and scanned PDFs when "Ultra" is chosen (digital PDFs are extracted locally in Myntos), and receives no data for "Lite", "Medium", "Smart", or background reading on "Analysis"',
  'EU (Vertex AI EU-multiregion `eu`), uten modelltrening og med kun kortvarig minnebuffer i RAM (`EPHEMERAL`, aldri lagret på disk). Google lagrer ikke forespørslene dine til vanlig, men automatiske sikkerhetsfiltre kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager for misbrukskontroll':
    'EU (Vertex AI EU multi-region `eu`), without model training and with only short-lived in-memory caching in RAM (`EPHEMERAL`, never stored on disk). Google does not ordinarily retain your requests, though automated safety filters may in exceptional cases retain a flagged request in the EU for up to 90 days for abuse review',
  'Tar imot betalingen for en KI-plan, bare når en eier kjøper en. Får beløpet, planens navn og en tilfeldig referanse fra oss, ikke selskapets navn eller noe fra regnskapet. Kort- eller kontoopplysningene gir du til Mollie selv, og for dem er Mollie selv behandlingsansvarlig':
    'Processes payment for an AI plan, only when an owner purchases one. Receives the amount, plan name, and a random reference from us, never the company name or anything from the books. You provide card or bank details directly to Mollie, for which Mollie is an independent data controller',
  'EØS. Selskapet er i Nederland': 'EEA. The company is based in the Netherlands',
  'Databaseleverandør i EØS': 'Database provider in the EEA',
  'PostgreSQL-databasen med konto- og regnskapsdata':
    'PostgreSQL database holding account and accounting data',
  'EØS-region': 'EEA region',
  'Kun hvis du velger å logge inn med dem': 'Only if you choose to sign in with them',
  'Se leverandørens egen personvernerklæring': 'See the provider\'s own privacy policy',
  'Idura (Idura ApS, del av Stø AS, som driver BankID)':
    'Idura (Idura ApS, part of Stø AS, which operates BankID)',
  'Innlogging med BankID, kun hvis du velger det. Ser at du logger inn hos Myntos med BankID, og gir oss en fast brukeridentifikator og navnet ditt. Vi ber ikke om fødselsnummeret ditt':
    'Sign-in with BankID, only if you choose it. Sees that you sign in to Myntos with BankID, and provides us with a persistent user identifier and your name. We do not request your national identity number',
  'EU. Selskapet er i Danmark, og lover i sin databehandleravtale å ikke overføre personopplysninger ut av EU':
    'EU. The company is based in Denmark and commits in its data processing agreement not to transfer personal data outside the EU',
  'Tilgangspunkt for e-faktura over Peppol, bare for selskaper som registrerer seg for det. Får selskapets navn, organisasjonsnummer og forretningsadresse, hver faktura som sendes, og leverandørfakturaer som sendes til selskapet dersom mottak er slått på':
    'Access point for e-invoicing over Peppol, only for companies that register for it. Receives the company\'s name, organisation number, and business address, each invoice sent, and supplier invoices addressed to the company if receiving is enabled',
  'EØS. Selskapet er i Belgia og driver tilgangspunktet i EØS':
    'EEA. The company is based in Belgium and operates the access point in the EEA',
  'Skatteetaten, Altinn, Digitaliseringsdirektoratet':
    'Skatteetaten, Altinn, Norwegian Digitalisation Agency (Digdir)',
  'Mottakere av innleveringer du selv sender inn': 'Recipients of filings you submit yourself',
  'Norge, og de er selvstendig behandlingsansvarlige for det du sender':
    'Norway, and they are independent data controllers for what you submit',
  'Utover dette utleverer vi opplysninger bare når vi er rettslig forpliktet til det, for eksempel ved pålegg fra domstol eller politi.':
    'Beyond this, we disclose information only when legally required to do so, such as under a court order or police demand.',
  'Databasen ligger i en EØS-region, og bilagsarkivet ligger i en R2-bøtte opprettet med jurisdiksjon «eu», som teknisk holder objektene innenfor EØS. API-et, programmet som tar imot og behandler det du gjør i Myntos, kjører på vår egen server i Norge. Dette er valgt fordi norske bokføringsregler stiller krav til hvor regnskapsmateriale kan oppbevares, ikke som en preferanse. Regnskaps- og kontodata overføres ikke ut av EØS for egne formål.':
    'The database is hosted in an EEA region, and the voucher archive lives in an R2 bucket created with "eu" jurisdiction, technically confining objects to the EEA. The API, the program that receives and processes what you do in Myntos, runs on our own server in Norway. This is chosen because Norwegian bookkeeping rules restrict where accounting material may be stored, not merely as a preference. Accounting and account data are never transferred outside the EEA for our own purposes.',
  'En faktura du sender som EHF, går gjennom tilgangspunktet vårt i EØS til kundens tilgangspunkt. Det har kunden valgt selv, slik kunden også velger hvor e-posten sin ligger.':
    'An invoice you send as EHF passes through our EEA access point to your customer\'s access point. Your customer chose that access point themselves, just as they choose where their email is hosted.',
  'Kontoopplysninger:': 'Account details:',
  'så lenge du har en konto. Du kan slette den selv under':
    'for as long as you have an account. You can delete it yourself under',
  '. Da fjernes e-postadressen, passordet, innlogging med Google, Microsoft og BankID, koblingen til ID-porten med fødselsnummeret, alle økter og all tilgang. Har du ført noe i et regnskap, blir navnet ditt stående på det du førte, og ingenting annet om deg: regnskapet er selskapets, og bokføringsloven krever at det går an å se hvem som registrerte hver føring så lenge regnskapet oppbevares. Er du eneste eier av et regnskap som andre bruker eller som har innhold, må du gi det videre til en ny eier, eller slette selskapet, først.':
    '. Doing so removes your email address, password, Google, Microsoft, and BankID sign-in links, your ID-porten link and national identity number, all sessions, and all access. If you have posted entries in a set of books, your name remains attached to what you posted, and nothing else about you: the books belong to the company, and the Norwegian Bookkeeping Act requires that it remain possible to see who recorded each entry for as long as the books are retained. If you are the sole owner of a company used by others or containing entries, you must transfer ownership to a new owner, or delete the company, first.',
  'API-nøkler:': 'API keys:',
  'slutter å virke når de stoppes, etter et år, eller etter 30 dager uten bruk. Sletter du kontoen, stoppes nøklene dine og programnavnet fjernes. Har nøkkelen ført noe, blir navnet den fikk stående på det den førte, som navnet ditt.':
    'stop working when revoked, after one year, or after 30 days of inactivity. If you delete your account, your keys are revoked and the client application name is removed. If a key has posted entries, the name given to the key remains on those entries, just like your name.',
  'Tilbakemeldinger:': 'Feedback:',
  'til du trekker dem tilbake, eller til ett år etter at vi har markert dem som ferdige eller som noe vi ikke gjør. Det vi fortsatt arbeider med, beholdes til vi er ferdige. Spam slettes når vi ser den.':
    'until you withdraw them, or until one year after we mark them as completed or declined. Items we are still working on are kept until finished. Spam is deleted when seen.',
  'Feil på serveren:': 'Server errors:',
  'når noe går galt hos oss, lagrer vi hva i koden som feilet, hvor ofte og når. Ikke hvem det gjaldt, selskapet, IP-adressen eller hva som sto i forespørselen. Slettes 90 dager etter at feilen sist skjedde.':
    'when something goes wrong on our end, we record which part of the code failed, how often, and when, never who it affected, the company, the IP address, or the request payload. Deleted 90 days after the error last occurred.',
  'Tekniske feil (server og nettleser):': 'Technical errors (server and browser):',
  'når noe går galt i koden vår på serveren eller i nettleseren, lagrer vi hva i koden som feilet, hvilken rute eller side det skjedde på (uten id-er eller parametere), hvor ofte og når. Nettleserfeil sendes uten informasjonskapsler og uten å skrives til tilgangsloggen. Vi lagrer aldri hvem det gjaldt, selskapet, IP-adressen, feilmeldingstekst eller hva som sto i forespørselen. Slettes 90 dager etter at feilen sist skjedde.':
    'when something goes wrong in our code on the server or in the browser, we record which part of the code failed, which route or page it occurred on (without IDs or query parameters), how often, and when. Browser errors are sent without cookies and are excluded from the access log. We never store who was affected, the company, the IP address, error message text, or request content. Deleted 90 days after the error last occurred.',
  'Anonyme KI-spørsmål:': 'Anonymous AI questions:',
  'spørsmål stilt i Myntos sine KI-bokser og på «Analyse» lagres kun i maskert og anonym form (uten bruker, selskap, IP-adresse, navn, kontaktopplysninger eller beløp) for å forbedre tjenesten, og slettes automatisk etter 30 dager.':
    'questions asked in Myntos\'s AI boxes and on "Analysis" are stored only in redacted, anonymous form (without user, company, IP address, names, contact details, or amounts) to improve the service, and are deleted automatically after 30 days.',
  'Teknisk logg over KI-arbeid i bakgrunnen:': 'Technical log of AI work in the background:',
  'hvilket steg, hvor lang tid det tok, hvilken modell, eventuell feilkode og dokumentets interne nummer, knyttet til selskapets kjøring, men aldri innhold. Slettes automatisk etter 30 dager, og med en gang hvis en administrator sletter KI-analysene. Hva slags kjøring det var, når den gikk og hvordan den endte, lagres sammen med KI-analysene.':
    'which step, how long it took, which model, any error code, and the document\'s internal number, tied to the company\'s run, but never content. Deleted automatically after 30 days, and immediately if an administrator deletes the AI analyses. What kind of run it was, when it ran, and how it ended are stored with the AI analyses.',
  'Øktopplysninger (IP og nettleser):': 'Session details (IP and browser):',
  'beholdes en periode etter utlogging fordi «når og hvorfra ble jeg logget ut» er et spørsmål som stilles etter en hendelse. De slettes med kontoen.':
    'retained for a period after sign-out because "when and from where was I signed out" is a question asked after an incident. They are deleted with your account.',
  'Regnskapsdata:': 'Accounting data:',
  'så lenge selskapet bruker Myntos. Når en eier sletter selskapet, slettes regnskapet med en gang hvis ingenting er ført i det. Er noe ført, låses det i stedet: ingen kan arbeide i det, og det oppbevares til 31. desember fem år etter det siste regnskapsåret med føringer, fordi bokføringsloven § 13 krever at selskapet har regnskapet så lenge. Dagen etter slettes det for godt, bilagene også. Til da kan en eier åpne det igjen. Last ned SAF-T-filene før du sletter selskapet; de er selskapets egen kopi.':
    'for as long as the company uses Myntos. When an owner deletes a company, the books are deleted immediately if nothing has been posted. If anything has been posted, the books are locked instead: nobody can work in them, and they are retained until 31 December five years after the last financial year with entries, because the Norwegian Bookkeeping Act (bokføringsloven) § 13 requires the company to retain its books that long. The next day everything is permanently deleted, including vouchers. Until then, an owner can reopen it. Download your SAF-T files before deleting the company; they are the company\'s own copy.',
  'så lenge selskapet finnes i Myntos, og de slettes med det. Sletter du kontoen, står kjøpet igjen på selskapet. Hvem som kjøpte det, blir stående bare hvis navnet ditt uansett blir stående på noe du har ført.':
    'for as long as the company exists in Myntos, and deleted along with it. If you delete your account, the purchase record remains on the company; who made the purchase remains attached only if your name is already retained on entries you posted.',
  'KI-analysene (sammendrag og merker per bilag, det som er lest fra dokumentene, rapporter fra «Dyp analyse» og «KI-revisor», og avviste funn):':
    'AI analyses (per-voucher summaries and tags, what was read from the documents, "Deep analysis" and "AI auditor" reports, and dismissed findings):',
  'lagres i databasen vår i EØS så lenge selskapet finnes i Myntos, eller til en administrator sletter dem med «Slett KI-analysene» på «Analyse». De slettes også sammen med selskapet og bilagene når selskapet slettes for godt. Når KI er slått av for selskapet, leses ingen nye bilag, «Dyp analyse» og «KI-revisor» kan ikke startes, og ingenting av det som er lagret brukes på «Analyse».':
    'stored in our database in the EEA for as long as the company exists in Myntos, or until an administrator deletes them with "Delete AI analyses" on "Analysis". They are also deleted together with the company and vouchers when the company is permanently deleted. When AI is turned off for the company, no new vouchers are read, "Deep analysis" and "AI auditor" cannot be started, and nothing stored is used on "Analysis".',
  'Tekniske innloggingsforsøk og utløpte invitasjoner:':
    'Technical sign-in attempts and expired invitations:',
  'kortlevde, og ryddes bort som vedlikehold.': 'short-lived, and cleaned up as routine maintenance.',
  'Passord lagres som Argon2id-hash, aldri i lesbar form.':
    'Passwords are stored as Argon2id hashes, never in plaintext.',
  'Økt-, invitasjons- og API-nøkler lagres bare som SHA-256-hash.':
    'Session, invitation, and API tokens are stored only as SHA-256 hashes.',
  'En API-nøkkel virker bare en gang før den byttes til kortlivede nøkler som fornyes, og en gammel nøkkel som dukker opp igjen stopper hele nøkkelen. Alt en nøkkel vil sende ut av Myntos, som en melding til Skatteetaten, venter på at personen godkjenner det, hver gang. Ingen nøkkel kan flytte penger, endre kontonummer eller endre hvem som har tilgang.':
    'An API key works only once before being exchanged for short-lived rotating tokens, and reuse of an old token revokes the entire key. Anything a key attempts to send outside Myntos, such as a filing to Skatteetaten, waits for the user\'s explicit approval every time. No key can move money, change a bank account number, or modify access permissions.',
  'All trafikk går over HTTPS, og øktkapselen sendes bare over HTTPS.':
    'All traffic runs over HTTPS, and the session cookie is transmitted exclusively over HTTPS.',
  'En økt kan trekkes tilbake umiddelbart. Både «logg meg ut overalt» og stenging av en kompromittert konto virker med en gang, fordi databasen er den som avgjør om en økt er gyldig.':
    'Any session can be revoked immediately. Both "sign out everywhere" and locking a compromised account take effect right away, because the database is authoritative for whether a session is valid.',
  'En økt utløper etter 7 dager, og etter 24 timer uten aktivitet.':
    'A session expires after 7 days, and after 24 hours of inactivity.',
  'Tilgang til produksjonsdata er begrenset til det som er nødvendig for drift.':
    'Access to production data is restricted to what is strictly necessary for operations.',
  'Blir personopplysninger utsatt for et brudd som medfører risiko for deg, varsler vi Datatilsynet innen 72 timer og deg direkte der loven krever det.':
    'If personal data suffers a breach posing a risk to you, we notify the Norwegian Data Protection Authority (Datatilsynet) within 72 hours and notify you directly where required by law.',
  'Etter personvernforordningen har du rett til å:': 'Under the GDPR, you have the right to:',
  få: 'request',
  innsyn: 'access',
  'i hvilke opplysninger vi har om deg,': 'to the personal data we hold about you,',
  rettet: 'rectification',
  'opplysninger som er feil,': 'of inaccurate personal data,',
  'få opplysninger': 'have personal data',
  slettet: 'erased',
  'få opplysningene': 'have your data',
  utlevert: 'provided',
  'i et maskinlesbart format. Regnskapsdata kan du dessuten eksportere selv, når du vil,':
    'in a machine-readable format (data portability). You can also export accounting data yourself whenever you wish,',
  'kreve at behandlingen': 'request that processing be',
  begrenses: 'restricted',
  ', og': ', and',
  protestere: 'object',
  'mot behandling vi bygger på berettiget interesse.':
    'to processing we base on legitimate interest.',
  'Send forespørselen til': 'Send your request to',
  '. Vi svarer innen 30 dager. Er du uenig i hvordan vi håndterer det, kan du klage til':
    '. We respond within 30 days. If you disagree with how we handle it, you can lodge a complaint with',
  Datatilsynet: 'the Norwegian Data Protection Authority (Datatilsynet)',
  'Myntos er et verktøy for næringsvirksomhet og er ikke rettet mot barn. Vi samler ikke bevisst inn opplysninger om personer under 16 år.':
    'Myntos is a business tool and is not directed at children. We do not knowingly collect personal data about anyone under 16 years of age.',
  'Endrer vi denne erklæringen, oppdaterer vi datoen øverst. Ved endringer av betydning varsler vi registrerte brukere på e-post før de trer i kraft. Tidligere versjoner kan spores i':
    'If we update this policy, we update the date at the top. For material changes, we notify registered users by email before they take effect. Earlier versions can be tracked in',
  kildekoden: 'the source code',
  ', som er offentlig, også for denne siden.': ', which is publicly available, including for this page.',
  'Se også': 'See also',
  ansvarsfraskrivelsen: 'the disclaimer',
  '. Programmet leveres uten garanti.': '. The software is provided without warranty.',

  // ===========================================================================
  // /vilkar/: Terms of use
  // ===========================================================================
  'Dette er avtalen mellom deg og oss om bruk av Myntos slik vi drifter det på myntos.no. Den er skrevet for å kunne leses, ikke for å være lang.':
    'This is the agreement between you and us governing your use of Myntos as hosted by us at myntos.no. It is written to be read, not to be long.',
  '1. Avtalen': '1. The agreement',
  '2. Kontoen din': '2. Your account',
  '3. Hva tjenesten er': '3. What the service is',
  '4. Pris': '4. Pricing',
  '5. Dine data': '5. Your data',
  '6. Slik skal tjenesten ikke brukes': '6. Acceptable use',
  '7. Innlevering til myndighetene': '7. Filings to the authorities',
  '8. Endringer i tjenesten': '8. Changes to the service',
  '9. Oppsigelse': '9. Termination',
  '10. Ansvar': '10. Liability',
  '11. Rettigheter til programvaren': '11. Software rights',
  '12. Endringer i vilkårene': '12. Changes to these terms',
  '13. Lovvalg og tvister': '13. Governing law and disputes',
  '14. Kontakt': '14. Contact',
  Merk: 'Note',
  'Myntos leveres uten garanti og kan, som all programvare, inneholde feil, også i regnskapslogikk. Les':
    'Myntos is provided without warranty and, like all software, may contain errors, including in accounting logic. Read',
  'før du flytter et helt regnskap hit.': 'before moving an entire set of books here.',
  'Tjenesten leveres av': 'The service is provided by',
  '(org.nr. 938 193 045, Trondheim, Norge, «vi», «oss»). Avtalen inngås utelukkende med Lindeman Technologies AS som leverandør, ikke med enkeltpersoner, styremedlemmer, ansatte eller bidragsytere. Ved å opprette en konto eller bruke tjenesten inngår du denne avtalen. Aksepterer du ikke vilkårene, skal du ikke bruke tjenesten.':
    '(org. no. 938 193 045, Trondheim, Norway, "we", "us"). This agreement is entered into solely with Lindeman Technologies AS as provider, not with individual persons, directors, employees, or contributors. By creating an account or using the service, you enter into this agreement. If you do not accept these terms, you must not use the service.',
  'Oppretter du kontoen på vegne av et selskap eller en organisasjon, bekrefter du at du har myndighet til å binde den, og «du» i disse vilkårene betyr da også virksomheten.':
    'If you create the account on behalf of a company or organisation, you confirm that you have authority to bind it, and "you" in these terms also refers to that organisation.',
  'Vilkårene gjelder Myntos': 'These terms apply to Myntos',
  'som tjeneste hos oss': 'as a hosted service provided by us',
  '. Kjører du programvaren på egen infrastruktur, er det':
    '. If you run the software on your own infrastructure, it is',
  lisensen: 'the license',
  'som regulerer bruken av koden, og vi har ingen driftsavtale med deg.':
    'that governs use of the code, and we have no hosting agreement with you.',
  'Du må være myndig og kunne inngå avtale på egen eller virksomhetens hånd.':
    'You must be of legal age and have capacity to enter into an agreement on your own behalf or on behalf of your organisation.',
  'Opplysningene du registrerer, skal være riktige og holdes oppdatert.':
    'The details you register must be accurate and kept up to date.',
  'Du er ansvarlig for å sikre påloggingsopplysningene dine, og for alt som skjer på kontoen. Mistenker du misbruk, skal du bytte passord og si fra til oss.':
    'You are responsible for safeguarding your login credentials and for everything that happens on your account. If you suspect unauthorised use, you must change your password and notify us.',
  'Inviterer du andre inn i organisasjonen din, er du ansvarlig for hvilke roller de får og for hva de gjør med tilgangen.':
    'If you invite others into your organisation, you are responsible for the roles they are assigned and for what they do with that access.',
  'Kontoer er personlige. Ikke del samme pålogging mellom flere personer. Inviter dem i stedet; det koster ingenting.':
    'Accounts are personal. Do not share a single login among multiple people. Invite them instead; it costs nothing.',
  'Myntos er et regnskapsprogram for norske forhold: føring med dobbel bokføring, bilagsarkiv, faktura, lønn med a-melding, merverdiavgift, SAF-T-eksport og innlevering via Altinn. Hva tjenesten omfatter, står på':
    'Myntos is an accounting program built for Norwegian requirements: double-entry bookkeeping, voucher archive, invoicing, payroll with A-melding, VAT, SAF-T export, and filing via Altinn. What the service covers is listed on',
  '. Funksjoner som er merket som planlagt eller ikke støttet, er ikke en del av tjenesten før de er lansert.':
    '. Features marked as planned or not supported are not part of the service until they are launched.',
  'Vi lover ingen oppetid, responstid eller support. Det finnes ingen SLA, og tjenesten kan være utilgjengelig uten forvarsel.':
    'We do not promise any uptime, response time, or support. There is no SLA, and the service may be unavailable without prior notice.',
  'Regnskapsprogrammet koster': 'The accounting program costs',
  ', og det skal alltid være gratis. Vi tar ikke betalt for føring, bilagsarkiv, faktura, merverdiavgift, innlevering eller noe annet i regnskapsprogrammet, heller ikke for det som kommer senere, og KI-en på nivået «Lite» er med for alle. Se':
    ', and it will always remain free. We do not charge for bookkeeping, the voucher archive, invoicing, VAT, filings, or anything else in the accounting program, nor for future accounting features, and AI on the "Lite" level is included for everyone. See',
  prissiden: 'the pricing page',
  'for hva vi mener med det. Du kan dessuten alltid ta hele regnskapet med deg ut samme dag, fordi eksport er et lovkrav og ikke en funksjon vi kan låse.':
    'for what we mean by that. You can also take your entire set of books out on the same day at any time, because export is a statutory requirement, not a feature we can lock behind a paywall.',
  'Det eneste som koster penger, er en': 'The only paid offering is an',
  ': de større KI-nivåene «Medium» og «Smart», samt toppnivået «Ultra» i KI Pro og KI Ekspert, for et selskap. Planen er et valg, og ingenting i regnskapsprogrammet krever den. For en KI-plan gjelder dette:':
    ': the larger AI levels "Medium" and "Smart", as well as the flagship "Ultra" level on AI Pro and AI Expert, for a company. A plan is optional, and nothing in the accounting program requires one. The following terms apply to an AI plan:',
  'Ukentlig kvote:': 'Weekly quota:',
  'En KI-plan er et månedlig abonnement for ett selskap med en fast ukentlig kvote for «Medium» og «Smart» (og i KI Pro og KI Ekspert også «Ultra»), vist i prosent på':
    'An AI plan is a monthly subscription for one company with a fixed weekly quota for "Medium" and "Smart" (and on AI Pro and AI Expert also "Ultra"), shown as a percentage on',
  '. Ukekvoten gjenspeiler løpende kostnader Myntos har for selskapet, først og fremst bruk av betalte KI-modeller og direkte bankintegrasjon (PSD2). Ukekvoten nullstilles hver mandag kl. 00:00 norsk tid.':
    '. The weekly quota reflects ongoing variable costs Myntos incurs for the company, primarily paid AI model usage and direct bank integration (PSD2). The weekly quota resets every Monday at 00:00 Norwegian time.',
  'Pris og fakturering:': 'Price and billing:',
  'Prisen er den som står ved planen, med 25 % merverdiavgift, og faktureres månedlig på forskudd med 14 dagers forfall fra':
    'The price is the amount shown alongside the plan, plus 25% VAT, billed monthly in advance with 14-day payment terms by',
  'Lindeman Technologies AS (org.nr. 938 193 045)':
    'Lindeman Technologies AS (org. no. 938 193 045)',
  '. Fakturaen utstedes etter bokføringsforskriften § 5-1, sendes som e-faktura (EHF) når selskapet kan motta EHF, og som PDF på e-post (samt tilgjengelig i Myntos). Endrer vi prisene, varsles det før neste fakturaperiode.':
    '. Invoices are issued pursuant to the Norwegian Bookkeeping Regulation (bokføringsforskriften) § 5-1, sent as an e-invoice (EHF) when the company can receive EHF, and as PDF by email (as well as available in Myntos). Any price changes are announced before the next billing period.',
  'Endring og oppsigelse:': 'Changes and cancellation:',
  'Du kan bytte plan eller si opp abonnementet når som helst uten bindingstid. Oppgraderer du til en større plan midt i en måned, gjelder den høyere ukekvoten med en gang og mellomlegget for inneværende periode faktureres umiddelbart. Bytter du til en rimeligere plan, gjelder den nye prisen fra neste fakturaperiode uten ekstra kostnad nå. Ved oppsigelse beholder selskapet planen ut inneværende fakturaperiode, og det utstedes ingen ny faktura. Allerede påbegynt periode og mellomlegg ved oppgradering refunderes ikke.':
    'You can switch plans or cancel your subscription at any time with no lock-in. If you upgrade to a larger plan mid-month, the higher weekly quota applies immediately and the prorated difference for the current period is invoiced immediately. If you downgrade to a cheaper plan, the new price takes effect from the next billing period at no extra cost now. Upon cancellation, the company keeps the plan until the end of the current billing period and no further invoice is issued. Periods already started and upgrade differentials are non-refundable.',
  'EHF over Peppol (100 % gratis):': 'EHF over Peppol (100% free):',
  'Sending og mottak av EHF over Peppol koster 0 kr og har ingen betalt grense eller krav om KI-plan. For å hindre automatisert misbruk starter nye selskaper med en teknisk sikkerhetssperre som fjernes kostnadsfritt ved å sende en e-post til':
    'Sending and receiving EHF over Peppol costs NOK 0 and has no paid limit or AI plan requirement. To prevent automated abuse, new companies start with a technical anti-abuse safeguard that is removed free of charge by emailing',
  '. Innkommende leverandørfakturaer blir aldri avvist, og du kan alltid laste ned PDF- og EHF-filene uten grense.':
    '. Incoming supplier invoices are never rejected, and you can always download PDF and EHF files without limit.',
  'Når kvoten er brukt opp:': 'When the quota is exhausted:',
  'Svarer «Lite» resten av uken uten ekstra kostnad. Ubrukt kvote fra en uke overføres ikke til neste uke.':
    '"Lite" responds for the rest of the week at no extra charge. Unused weekly quota does not roll over to the next week.',
  'Hvem som kan bestille:': 'Who may subscribe:',
  'Bare eieren av selskapet kan inngå, endre eller si opp en KI-plan. Ved bestilling bekrefter eieren fullmakt til å binde selskapet og godtar vilkårene før abonnementet aktiveres.':
    'Only the owner of the company may subscribe to, change, or cancel an AI plan. When ordering, the owner confirms authority to bind the company and accepts the terms before the subscription activates.',
  'Alt du legger inn, enten det er bilag, føringer, kunder eller leverandører, er ditt. Vi tar ikke eierskap til noe av det, og vi bruker det ikke til egne formål: ikke annonser, ikke videresalg, ikke «bransjeinnsikt», ikke modelltrening. For personopplysninger i regnskapsdataene er du behandlingsansvarlig og vi databehandler; se':
    'Everything you enter, whether vouchers, journal entries, customers, or suppliers, is yours. We claim no ownership over any of it, and we do not use it for our own purposes: no ads, no resale, no "industry insights", no model training. For personal data within accounting records, you are the data controller and we are the data processor; see the',
  'Du kan eksportere dataene dine når du vil. Du er selv ansvarlig for':
    'You can export your data whenever you wish. You are yourself responsible for',
  'og for å oppfylle din egen bokførings- og oppbevaringsplikt etter norsk lov.':
    'and for fulfilling your own bookkeeping and retention obligations under Norwegian law.',
  'Du gir oss den tilgangen som er teknisk nødvendig for å lagre, vise og behandle innholdet ditt for å levere tjenesten, ikke mer. Vi ser ikke gjennom regnskapet ditt, med unntak av når du ber om hjelp med en konkret sak, eller når det er strengt nødvendig for å rette en feil eller stanse misbruk.':
    'You grant us only the access technically necessary to store, display, and process your content to deliver the service, and nothing more. We do not inspect your books except when you ask for help with a specific issue, or when strictly necessary to fix a bug or stop abuse.',
  'Du skal ikke:': 'You must not:',
  'bruke tjenesten til noe ulovlig, eller til å skjule eller forberede noe ulovlig,':
    'use the service for anything unlawful, or to conceal or prepare anything unlawful,',
  'forsøke å få tilgang til andres data, omgå tilgangskontroller, eller lete etter sårbarheter på andres kontoer,':
    'attempt to access other people\'s data, bypass access controls, or probe for vulnerabilities on other accounts,',
  'belaste tjenesten på en måte som går ut over andre, for eksempel automatisert masseinnsending, skraping eller lasttesting uten avtale,':
    'burden the service in a way that degrades it for others, such as automated bulk submissions, scraping, or load testing without prior agreement,',
  'laste opp skadelig programvare eller innhold du ikke har rett til å behandle,':
    'upload malicious software or content you have no right to process,',
  'gi deg ut for å være en annen, eller sende inn opplysninger til myndighetene på andres vegne uten fullmakt.':
    'impersonate someone else, or submit filings to the authorities on another\'s behalf without authorisation.',
  'Finner du en sikkerhetssvakhet, vil vi gjerne høre om den:':
    'If you discover a security vulnerability, we want to hear about it:',
  '. Rapporter i god tro, uten å hente ut andres data, er velkomne.':
    '. Good-faith reports, made without exfiltrating other users\' data, are welcome.',
  'Programvaren forbereder meldinger, men': 'The software prepares filings, but',
  'innsendingen og innholdet er ditt': 'the submission and its contents are yours',
  '. Innlevering krever din egen pålogging med ID-porten eller selskapets godkjente Altinn-systembruker, og du må kontrollere hver innlevering før den sendes. Du er alene ansvarlig for frister, for at det du sender er riktig og fullstendig, og for eventuelle konsekvenser av at det ikke er det.':
    '. Filing requires your own ID-porten login or the company’s approved Altinn system user, and you must review every filing before submitting it. You are solely responsible for deadlines, for ensuring what you submit is accurate and complete, and for any consequences if it is not.',
  'Vi utvikler Myntos fortløpende og kan endre, legge til eller fjerne funksjoner. Fjerner vi noe du er avhengig av, forsøker vi å varsle registrerte brukere i rimelig tid på forhånd. Eksportmulighetene er det siste vi ville fjerne. De er det som gjør at du kan gå.':
    'We develop Myntos continuously and may change, add, or remove features. If we remove something you depend on, we will try to notify registered users reasonably in advance. Export capabilities are the last thing we would ever remove. They are what make it possible for you to leave.',
  'Du kan slutte når som helst: last ned SAF-T-filene, slett selskapet, og slett kontoen. Det er ingen bindingstid og ingenting å si opp skriftlig. Et selskap med noe ført i oppbevares låst til oppbevaringstiden etter bokføringsloven er ute, og slettes for godt etterpå (se':
    'You can leave at any time: download your SAF-T files, delete the company, and delete your account. There is no lock-in period and nothing to cancel in writing. A company with posted entries is retained in a locked state until the statutory retention period under the Norwegian Bookkeeping Act expires, and permanently deleted afterwards (see the',
  'Vi kan stenge eller begrense en konto ved brudd på avsnitt 6, ved mistanke om misbruk, eller dersom vi må for å oppfylle en rettslig plikt. Vi varsler på e-post når vi kan, og gir deg normalt anledning til å hente ut dataene dine først, med mindre umiddelbar stenging er nødvendig for å beskytte andre.':
    'We may suspend or restrict an account for breaches of section 6, suspected abuse, or where required to comply with a legal obligation. We will notify you by email when possible and normally give you an opportunity to export your data first, unless immediate suspension is necessary to protect others.',
  'Skulle vi legge ned tjenesten, varsler vi i rimelig tid og i alle tilfeller så tidlig at du kan eksportere alt du har.':
    'Should we discontinue the service, we will provide reasonable advance notice, in every case early enough for you to export everything you have.',
  'Ansvarsfraskrivelsen og ansvarsbegrensningen': 'The disclaimer and limitation of liability',
  'er en del av disse vilkårene. Kort sagt: tjenesten leveres «som den er», uten garanti; verken programmet eller innebygde KI-forslag utgjør regnskaps-, skatte- eller juridisk rådgivning; og du er selv ansvarlig for å kontrollere alle bokføringer, forslag og innleveringer før bekreftelse eller innsending.':
    'are part of these terms. In short: the service is provided "as is", without warranty; neither the software nor built-in AI suggestions constitute accounting, tax, or legal advice; and you are yourself responsible for verifying all bookings, suggestions, and filings before confirmation or submission.',
  'Så langt norsk lov tillater det, er Lindeman Technologies AS (og selskapets styremedlemmer, ansatte og bidragsytere) ikke ansvarlige for tap, uriktige eller forsinkede innleveringer, tilleggsskatt, tvangsmulkt, gebyrer, renter eller andre sanksjoner. Eventuelle krav knyttet til tjenesten kan kun rettes mot':
    'To the fullest extent permitted by Norwegian law, Lindeman Technologies AS (and its directors, employees, and contributors) are not liable for losses, inaccurate or late filings, additional tax, enforcement fines, fees, interest, or other sanctions. Any claim relating to the service may be directed solely against',
  ', og i den grad direkte erstatningsansvar ikke kan utelukkes etter ufravikelig lov, er det samlede ansvaret begrenset til beløpet du har betalt til Lindeman Technologies AS for tjenesten de siste 12 månedene (0 kr dersom du bare bruker gratistjenesten).':
    ', and to the extent direct liability cannot be excluded under mandatory law, total aggregate liability is capped at the amount you paid to Lindeman Technologies AS for the service during the preceding 12 months (NOK 0 if you only use the free service).',
  'Er du forbruker etter norsk rett, gjelder begrensningene bare så langt forbrukerlovgivningen tillater. Ingenting her begrenser ansvar for forsett eller grov uaktsomhet.':
    'If you are a consumer under Norwegian law, these limitations apply only to the extent permitted by mandatory consumer protection legislation. Nothing here limits liability for wilful misconduct or gross negligence.',
  'Kildekoden til Myntos er offentlig og lisensiert under':
    'The source code for Myntos is publicly available and licensed under',
  '. Den lar deg lese, kjøre, endre og drifte Myntos på egen infrastruktur, uten å betale oss og uten avtale med oss, men':
    '. It lets you read, run, modify, and self-host Myntos on your own infrastructure without paying us and without an agreement with us, but',
  'ikke tilby Myntos til andre som en driftet tjeneste':
    'not offer Myntos to others as a hosted service',
  '. Det er en lisens for innsyn og egen bruk, ikke en åpen lisens. Navn, logo og merke tilhører oss, og lisensen gir ingen rett til dem. Ved motstrid mellom disse vilkårene og lisensteksten om selve koden, går lisensen foran.':
    '. It is a source-available license for inspection and self-use, not a permissive OSI license. The name, logo, and brand belong to us, and the license grants no rights to them. In the event of conflict between these terms and the license text regarding the code itself, the license prevails.',
  'Vi kan endre vilkårene. Datoen øverst viser når de sist ble endret, og ved endringer av betydning varsler vi registrerte brukere på e-post før de trer i kraft. Fortsatt bruk etter at en endring har trådt i kraft, regnes som aksept. Er du uenig, kan du eksportere dataene dine og slutte.':
    'We may update these terms. The date at the top shows when they were last revised, and for material changes we notify registered users by email before they take effect. Continued use after a change takes effect constitutes acceptance. If you disagree, you may export your data and stop using the service.',
  'Avtalen er underlagt': 'This agreement is governed by',
  'norsk rett': 'Norwegian law',
  '. Vi prøver å løse uenighet ved en e-post først; lykkes ikke det, er verneting Oslo tingrett, med mindre ufravikelig lovgivning gir deg rett til et annet.':
    '. We try to resolve disagreements by email first; if that does not succeed, the agreed venue is Oslo District Court (Oslo tingrett), unless mandatory law entitles you to another venue.',
  '. Det er også adressen for innsyn, sletting og alt annet som står i':
    '. That is also the address for access requests, erasure, and everything else set out in the',

  // /ki/about/ & /personvern/: read-only shared company mailbox for KI
  'kan en eier eller administrator koble til en delt selskapse-postboks (for eksempel':
    'an owner or administrator can connect a shared company mailbox (for example',
  ') via Microsoft 365 / Outlook (OAuth 2.0 med kun':
    ') via Microsoft 365 / Outlook (OAuth 2.0 with read-only',
  ') eller kryptert IMAP (SSL/TLS port 993 eller STARTTLS port 143).':
    ') or encrypted IMAP (SSL/TLS port 993 or STARTTLS port 143).',
  'Myntos laster aldri ned eller lagrer hele innboksen i databasen. Når du stiller et spørsmål i KI-chat eller på forsiden, søker Myntos direkte i postboksen med skrivebeskyttede kall (':
    'Myntos never downloads or stores the entire inbox in the database. When you ask a question in AI chat or on the overview, Myntos searches the mailbox directly with read-only calls (',
  '/ IMAP': '/ IMAP',
  '), slik at meldinger aldri merkes som lest, flyttes eller slettes.':
    '), so messages are never marked as read, moved, or deleted.',
  'bare de få matchende e-postene (avsender, emne, dato, vedleggsnavn og avkortet tekstutdrag) sendes til selskapets valgte KI-modell (Løynd / Vertex AI i EØS som standard) for å svare på spørsmålet, og e-postinnhold skrives aldri til driftsloggen.':
    'only the few matching emails (sender, subject, date, attachment names, and truncated text excerpts) are sent to the company\'s chosen AI model (Løynd / Vertex AI in the EEA by default) to answer the question, and email content is never written to operational logs.',
  'OAuth-tokens og IMAP-passord lagres kryptert (Fernet) og slettes umiddelbart når postboksen kobles fra eller selskapet lukkes.':
    'OAuth tokens and IMAP passwords are stored encrypted (Fernet) and deleted immediately when the mailbox is disconnected or the company is closed.',
  'En eier eller administrator kan under': 'An owner or administrator can, under',
  'koble til en delt selskapse-postboks via Microsoft 365 / Outlook (':
    'connect a shared company mailbox via Microsoft 365 / Outlook (',
  ') eller kryptert IMAP (port 993 eller STARTTLS på port 143). Myntos synkroniserer eller lagrer ikke e-postmeldinger eller vedlegg i databasen: ved spørsmål i KI-chat søker Myntos direkte i postboksen med ren lesetilgang og sender kun avkortede tekstutdrag fra matchende e-poster til selskapets valgte KI-modell (Løynd / Vertex AI i EØS som standard). Påloggingsdata (OAuth-tokens eller IMAP-passord) lagres Fernet-kryptert hos Myntos og slettes umiddelbart ved frakobling eller sletting av selskapet. E-postleverandøren du selv bruker (for eksempel Microsoft, Google eller domeneforhandler) behandler e-posten din etter sin egen avtale og lagringsregion.':
    ') or encrypted IMAP (port 993 or STARTTLS on port 143). Myntos does not sync or store email messages or attachments in its database: when you ask a question in AI chat, Myntos searches the mailbox directly with read-only access and sends only truncated text excerpts from matching emails to the company\'s chosen AI model (Løynd / Vertex AI in the EEA by default). Credentials (OAuth tokens or IMAP passwords) are stored Fernet-encrypted in Myntos and deleted immediately when disconnected or when the company is deleted. The email provider you use (for example Microsoft, Google, or your domain registrar) processes your email under its own agreement and storage region.',
  'Sist oppdatert 14. desember 2026.': 'Last updated 14 December 2026.',
  'Det som kan koste penger i Myntos, er en valgfri': 'What can cost money in Myntos is an optional',
  '(større KI-nivåer og tilgang til direkte PSD2-bankkobling) samt stykkpris på gjennomførte utgående bankbetalinger via PSD2. Begge deler er helt valgfritt, og ingenting i regnskapsprogrammet krever dem. For betalte planer og PSD2-betalinger gjelder dette:':
    '(larger AI tiers and access to direct PSD2 bank integration) plus per-transaction pricing for completed outgoing PSD2 bank payments. Both are completely optional, and nothing in the accounting software requires them. The following applies to paid plans and PSD2 payments:',
  'Direkte bankkobling og bankbetalinger (PSD2):':
    'Direct bank integration and bank payments (PSD2):',
  'Direkte PSD2-bankkobling via ZTL Payment krever et aktivt betalt abonnement og er ikke inkludert i gratisplanen eller i en gratis prøveperiode. Kontokobling, sanntidssaldo og automatisk kontoutskriftssynk inngår i det betalte abonnementet. Før selskapet kan opprette eller godkjenne utgående betalinger via PSD2, må selskapets eier eksplisitt godta gebyravtalen for bankbetalinger. Gjennomførte utgående PSD2-betalinger koster':
    'Direct PSD2 bank integration via ZTL Payment requires an active paid subscription and is not included on the free plan or during a free trial. Account connection, real-time balances, and automatic statement sync are included in the paid subscription. Before the company can initiate or approve outgoing PSD2 payments, a company owner must explicitly accept the bank payment fee agreement. Completed outgoing PSD2 payments cost',
  'per innenlands betaling,': 'per domestic payment,',
  'per innenlands lønnstransaksjon og': 'per domestic salary transaction, and',
  'for utenlandsbetaling (alle priser eks. mva; 25 % mva legges til på faktura). Påløpte gebyrer overføres fra måned til måned og faktureres månedlig med § 5-1-faktura (EHF/PDF) først når samlet ufakturert beløp ved månedsslutt når minst':
    'for international payments (all prices excl. VAT; 25% VAT is added on the invoice). Accrued fees roll over from month to month and are invoiced monthly via a § 5-1 invoice (EHF/PDF) only once total unbilled fees at month end reach at least',
  '100,00 kr eks. mva': 'NOK 100.00 excl. VAT',
  '. Avbrutte, avviste eller ufullførte betalinger koster 0 kr. Filbasert bankavstemming (camt.053, OCR/camt.054 og pain.001) er alltid gratis.':
    '. Cancelled, rejected, or unexecuted payments cost NOK 0. File-based bank reconciliation (camt.053, OCR/camt.054, and pain.001) is always free.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: [KR_AMOUNT_PATTERN],
};

export default bundle;
