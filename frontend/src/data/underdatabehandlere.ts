/**
 * Delt oversikt over underdatabehandlere og tredjeparter for Myntos (myntos.no).
 *
 * Brukes av både /personvern/ og /databehandleravtale/, slik at listen over
 * underdatabehandlere, roller og lagringssteder i EØS alltid er helt identisk
 * mellom personvernerklæringen og databehandleravtalen (GDPR art. 28).
 *
 * Endringer i driftsinfrastruktur (core/config.py, infra/cloudflare,
 * integrasjoner) skal oppdateres her i samme endring.
 */

export interface Underleverandor {
  readonly id: string;
  readonly navn: string;
  readonly rolle: string;
  /**
   * Valgfri variant av `rolle` for /databehandleravtale/ der personvernerklæringen
   * viser til interne avsnittsnumre (for eksempel «avsnitt 3d2, 3d4»).
   */
  readonly dpaRolle?: string;
  readonly sted: string;
  /**
   * True for underdatabehandlere som behandler regnskaps- eller kontodata på
   * vegne av Lindeman Technologies AS under databehandleravtalen (GDPR art. 28).
   * False for selvstendig behandlingsansvarlige (myndigheter, betalingsformidler
   * for valgfrie kortkjøp), valgfrie innloggingsleverandører som brukeren selv
   * har konto hos, og annonsemåling på utloggede offentlige sider (som aldri
   * kjører på innloggede regnskapssider).
   */
  readonly iDatabehandleravtale: boolean;
}

export const UNDERLEVERANDORER: readonly Underleverandor[] = [
  {
    // Applikasjonsserveren som kjører API-et på api.myntos.no (Sandefjord, Norge).
    id: 'gigahost',
    navn: 'Gigahost AS',
    rolle: 'Drift av applikasjonsserveren (API) som behandler forespørsler i Myntos',
    sted: 'Norge (Sandefjord, norsk-eid datasenter)',
    iDatabehandleravtale: true,
  },
  {
    // Administrert PostgreSQL i Frankfurt (AWS eu-central-1).
    id: 'neon',
    navn: 'Neon (PostgreSQL)',
    rolle: 'PostgreSQL-databasen med konto- og regnskapsdata',
    sted: 'EØS (Frankfurt, Tyskland, eu-central-1)',
    iDatabehandleravtale: true,
  },
  {
    // API-et er ikke her: det kjører på vår egen server i Norge (se Gigahost AS).
    id: 'cloudflare',
    navn: 'Cloudflare',
    rolle: 'Levering av nettstedet myntos.no, og dokumentlageret (R2) der bilagene ligger',
    sted: 'Dokumentlageret i EØS, i en R2-bøtte opprettet med jurisdiksjon «eu». Nettstedet leveres fra Cloudflares globale nett',
    iDatabehandleravtale: true,
  },
  {
    // Egen rad, fordi stedet er et annet: Cloudflare lover ikke at e-post
    // behandles i EØS, slik R2-bøtta gjør. Utgående e-post inneholder ingen
    // regnskapsdata; for innkommende bilag på @myntos.no er det avsenderen som
    // sender e-post over vanlig internett-SMTP via Cloudflare Email Routing.
    // Se docs/ARCHITECTURE.md og docs/integrations/mottak.md.
    id: 'cloudflare-email',
    navn: 'Cloudflare Email Sending og Email Routing',
    rolle: 'Utgående e-post (invitasjoner, verifisering, passordlenker; aldri regnskapsdata) og innkommende e-post til selskapets egen @myntos.no-adresse for bilagsmottak (videresendes direkte til Myntos i Norge og lagres i EØS)',
    sted: 'Cloudflares globale nett i transit; ikke bundet til EØS. Lagrede vedlegg og metadata ligger utelukkende i EØS (Norge/EU)',
    iDatabehandleravtale: true,
  },
  {
    id: 'loynd',
    navn: 'Løynd',
    rolle: 'KI-forslag, «Analyse», «KI-revisor» og KI-chat: bilag du laster opp (selve filene: PDF-er til tekstuthenting, bilder leses av modellen), offentlige opplysninger om selskapet fra Enhetsregisteret, en frivillig setning du selv skriver om bilaget, salgsbeskrivelsen du skriver i fakturaskjemaet, bilder du legger i en KI-boks, bilagsopplysninger fra perioden når noen åpner «Analyse» (dato, beløp, konto, beskrivelse, linjetekst og motpartsnavn, ikke selve bilagsfilene), et sammenstilt sammendrag av periodens tall, fordelinger, største motparter, faste kostnader og sammendrag av de største bilagene når noen starter «Dyp KI-analyse» eller «KI-revisor» (for «KI-revisor» også funn fra våre faste regnskapskontroller), og et sammendrag av regnskapet samt relevante bokførte bilag når noen stiller spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se avsnitt 3d2, 3d4 og /ki/about/',
    dpaRolle: 'KI-forslag, «Analyse», «KI-revisor» og KI-chat: bilag som lastes opp (PDF-er til tekstuthenting, bilder leses av modellen), offentlige opplysninger fra Enhetsregisteret, frivillige bilags- og fakturabeskrivelser, bilder i KI-boks, bilagsopplysninger for «Analyse» (uten bilagsfilene), sammenstilte periodesammendrag og kontrollfunn for «Dyp KI-analyse» og «KI-revisor», samt regnskapssammendrag og relevante bokførte bilag ved spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se punkt 6 og /ki/about/',
    sted: 'EØS, uten lagring. Nivået «Lite», alle bilder og bakgrunnslesing av bilag for «Analyse» på Løynds egne servere i Norge; «Medium» og «Smart» (også for «Dyp KI-analyse», «KI-revisor» og KI-chat når det velges) der når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler',
    iDatabehandleravtale: true,
  },
  {
    // Kun når noen i et selskap med «KI Pro» eller «KI Ekspert» velger nivået «Ultra».
    // Bilder og rå PDF-er sendes aldri hit (kun uthentet tekst).
    id: 'vertex-ai',
    navn: 'Google Cloud (Vertex AI)',
    rolle: 'Kun når en bruker i et selskap med «KI Pro» eller «KI Ekspert» aktivt velger nivået «Ultra» i KI-chat, bilagsforslag, fakturaforslag, «Dyp KI-analyse» eller «KI-revisor». Mottar bare uthentet tekst (aldri bilder eller rå PDF-er) og ingen data for «Lite», «Medium», «Smart» eller bakgrunnslesing på «Analyse»',
    sted: 'EU (Vertex AI EU-multiregion `eu`), uten modelltrening og med kun kortvarig minnebuffer i RAM (`EPHEMERAL`, aldri lagret på disk). Google lagrer ikke forespørslene dine til vanlig, men automatiske sikkerhetsfiltre kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager for misbrukskontroll',
    iDatabehandleravtale: true,
  },
  {
    // Bare for selskaper som registrerer seg for e-faktura. Se docs/integrations/peppol.md.
    id: 'ademico',
    navn: 'Ademico Software',
    rolle: 'Tilgangspunkt for e-faktura over Peppol, bare for selskaper som registrerer seg for det. Får selskapets navn, organisasjonsnummer og forretningsadresse, hver faktura som sendes, og leverandørfakturaer som sendes til selskapet dersom mottak er slått på',
    sted: 'EØS. Selskapet er i Belgia og driver tilgangspunktet i EØS',
    iDatabehandleravtale: true,
  },
  {
    // Databehandler, ikke en leverandør du selv har konto hos: Idura formidler
    // BankID-innloggingen til oss.
    id: 'idura',
    navn: 'Idura (Idura ApS, del av Stø AS, som driver BankID)',
    rolle: 'Innlogging med BankID, kun hvis du velger det. Ser at du logger inn hos Myntos med BankID, og gir oss en fast brukeridentifikator og navnet ditt. Vi ber ikke om fødselsnummeret ditt',
    sted: 'EU. Selskapet er i Danmark, og lover i sin databehandleravtale å ikke overføre personopplysninger ut av EU',
    iDatabehandleravtale: true,
  },
  {
    // Bare når en eier kjøper en KI-plan med kort via Mollie.
    id: 'mollie',
    navn: 'Mollie (Mollie B.V.)',
    rolle: 'Tar imot betalingen for en KI-plan, bare når en eier kjøper en. Får beløpet, planens navn og en tilfeldig referanse fra oss, ikke selskapets navn eller noe fra regnskapet. Kort- eller kontoopplysningene gir du til Mollie selv, og for dem er Mollie selv behandlingsansvarlig',
    sted: 'EØS. Selskapet er i Nederland',
    iDatabehandleravtale: false,
  },
  {
    id: 'oidc-google-microsoft',
    navn: 'Google, Microsoft',
    rolle: 'Kun hvis du velger å logge inn med dem',
    sted: 'Se leverandørens egen personvernerklæring',
    iDatabehandleravtale: false,
  },
  {
    // Kun for utloggede besøkende på offentlige sider og den anonyme
    // mellomlandingssiden /registrert/ (Advanced Consent Mode v2).
    id: 'google-ads',
    navn: 'Google Ireland Limited (Google Ads / Google-tagg)',
    rolle: 'Annonsemåling på offentlige sider og ved kontoopprettelse i Google Consent Mode v2 (Advanced-modus): uten samtykke sendes kun anonyme, kapselløse signaler uten informasjonskapsler; først etter «Godta» settes førsteparts annonsekapsler. Lastes aldri på innloggede regnskapssider eller /tilbakemelding/, og mottar aldri e-postadresse, navn, organisasjonsnummer eller regnskapsdata',
    sted: 'EØS (Irland), men Google kan overføre måledata til USA (Google LLC) etter EUs standardkontraktsvilkår og EU–US Data Privacy Framework. Gjelder aldri innloggede regnskapssider',
    iDatabehandleravtale: false,
  },
  {
    id: 'myndigheter',
    navn: 'Skatteetaten, Altinn, Digitaliseringsdirektoratet',
    rolle: 'Mottakere av innleveringer du selv sender inn',
    sted: 'Norge, og de er selvstendig behandlingsansvarlige for det du sender',
    iDatabehandleravtale: false,
  },
];

/** Underdatabehandlere omfattet av databehandleravtalen (GDPR art. 28). */
export const DATABEHANDLER_UNDERLEVERANDORER: readonly Underleverandor[] = UNDERLEVERANDORER.filter(
  (rad) => rad.iDatabehandleravtale,
);
