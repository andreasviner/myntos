/**
 * Oversikt over behandlingsgrunnlag (GDPR art. 6) vist på /personvern/.
 */
export interface BehandlingsgrunnlagRad {
  readonly formal: string;
  readonly data: string;
  readonly basis: string;
}

export const PERSONVERN_GRUNNLAG: readonly BehandlingsgrunnlagRad[] = [
  {
    formal: 'Opprette og drive kontoen din, og gi deg tilgang til regnskapet',
    data: 'Navn, e-postadresse, passordhash, medlemskap i organisasjon',
    basis: 'Avtale, GDPR art. 6(1)(b)',
  },
  {
    formal: 'Innlogging med Google eller Microsoft, når du velger det',
    data: 'Brukeridentifikator hos leverandøren, e-postadresse, navn',
    basis: 'Avtale, GDPR art. 6(1)(b)',
  },
  {
    formal: 'Innlogging med BankID, når du velger det',
    data: 'Brukeridentifikator hos Idura (et pseudonym), og navnet ditt når kontoen opprettes med BankID. Ikke fødselsnummer',
    basis: 'Avtale, GDPR art. 6(1)(b)',
  },
  {
    formal: 'Holde tjenesten sikker: gjenkjenne dine egne økter, stoppe passordgjetting, etterforske misbruk',
    data: 'IP-adresse, nettleserstreng, tidspunkt for innlogging og utlogging',
    basis: 'Berettiget interesse, GDPR art. 6(1)(f)',
  },
  {
    formal: 'Sende deg nødvendige meldinger om kontoen (invitasjon, verifisering, varsel om sikkerhetshendelse)',
    data: 'E-postadresse',
    basis: 'Avtale, GDPR art. 6(1)(b)',
  },
  {
    formal: 'Nøkler for KI-agenter og API, når selskapet har slått dem på',
    data: 'Nøkkelens navn, hvem som laget den, når og med hvilket program den sist ble brukt',
    basis: 'Avtale, GDPR art. 6(1)(b)',
  },
  {
    formal: 'Lese tilbakemeldinger om feil, forbedringer og ønsker, og svare på dem',
    data: 'Teksten, typen, siden, om den kom fra en person eller en KI-agent, og eventuell e-postadresse bare hvis du selv velger å oppgi den for svar. Ellers ikke hvem som sendte den',
    basis: 'Berettiget interesse i å rette feil og gjøre programmet bedre, GDPR art. 6(1)(f)',
  },
  {
    formal: 'Forstå hva brukere spør KI-en om, så vi kan forbedre svar og funksjoner',
    data: 'Spørsmålet du skrev i en KI-boks etter automatisk maskering av navn (selskap, bruker, kunder/leverandører), e-post, orgnr, fødselsnummer, kontonummer, telefonnummer, eksterne lenker og beløp, samt hvilken KI-flate og hvilket utfall som ble brukt. Ingen kobling til bruker, selskap eller IP-adresse',
    basis: 'Berettiget interesse i å forbedre tjenesten og KI-funksjonene, GDPR art. 6(1)(f). Slettes automatisk etter 30 dager (se avsnitt 3d4 og 8)',
  },
  {
    formal: 'Gjøre Myntos bedre med det selskapet har valgt å dele',
    data: 'På det øverste nivået bilag og føringer, også opplysninger om andre personer, og hvem som valgte nivået. De andre nivåene er anonyme',
    basis: 'Berettiget interesse i et program som leser bilag riktig, på selskapets eget valg, GDPR art. 6(1)(f). Se avsnitt 3d3',
  },
  {
    formal: 'Selge og levere en KI-plan',
    data: 'Hvilket selskap og hvilken plan, prisen, abonnementets start- og sluttdato, faktura-e-post og fakturahistorikk, eventuell Mollie-referanse ved engangskjøp, ukentlig forbruk på betalte nivåer, og hvem som aktiverte eller sa opp',
    basis: 'Avtalen om KI-planen, GDPR art. 6(1)(b). Se avsnitt 3d4',
  },
  {
    formal: 'Behandle regnskapsdataene du legger inn',
    data: 'Bilag, føringer, kunder og leverandører',
    basis: 'Vi er databehandler her, se avsnitt 3d',
  },
];
