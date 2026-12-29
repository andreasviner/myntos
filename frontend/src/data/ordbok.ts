/**
 * Regnskapsordbok: statisk kopi av de 41 oppslagsordene i
 * backend/src/myntos/domain/kontohjelp/catalogue.py (GLOSSARY_TERMS).
 *
 * Gir hvert begrep sin egen indekserbare side under /ordbok/<slug>/ med
 * DefinedTerm- og BreadcrumbList-data, samtidig som ordlyden holdes lik
 * Kontohjelp og de eksisterende engelske oversettelsene.
 */

export type OrdbokKategoriId =
  | "grunnleggende"
  | "mva"
  | "faktura-bank"
  | "arsoppgjor"
  | "lonn";

export interface OrdbokKategori {
  id: OrdbokKategoriId;
  tittel: string;
  ingress: string;
}

export interface OrdbokBegrep {
  slug: string;
  begrep: string;
  definisjon: string;
  /** Valgfri kort, komplett meta description (< 165 tegn) der første setning i `definisjon` er lengre. */
  metaBeskrivelse?: string;
  eksempel: string;
  kategori: OrdbokKategoriId;
  appPath: string;
  funksjonLenke: string;
}

export const ordbokKategorier: readonly OrdbokKategori[] = [
  {
    id: "grunnleggende",
    tittel: "Grunnbegreper og bokføring",
    ingress: "Debet, kredit, bilag, balanse, resultatregnskap, kontoplan og avskrivning.",
  },
  {
    id: "mva",
    tittel: "Merverdiavgift (MVA)",
    ingress: "Mva-grense, inngående og utgående mva, omvendt avgiftsplikt og mva-melding.",
  },
  {
    id: "faktura-bank",
    tittel: "Faktura, reskontro og bank",
    ingress: "EHF, kreditnota, kundefordringer, leverandørgjeld og bankavstemming.",
  },
  {
    id: "arsoppgjor",
    tittel: "Årsoppgjør, skatt og SAF-T",
    ingress: "Årsavslutning, skattemelding, næringsspesifikasjon, årsregnskap, RF-1086 og SAF-T.",
  },
  {
    id: "lonn",
    tittel: "Lønn og arbeidsgiver",
    ingress: "A-melding, arbeidsgiveravgift, forskuddstrekk, feriepenger og OTP.",
  },
];

export const ordbokBegreper: readonly OrdbokBegrep[] = [
  {
    slug: "debet-og-kredit",
    begrep: "Debet og kredit",
    definisjon: "De to sidene i dobbel bokføring. Hvert bilag må ha lik sum på debet og kredit. Eiendeler og kostnader øker på debet, mens inntekter, gjeld og egenkapital øker på kredit.",
    eksempel: "Når du betaler 1 000 kr i husleie (uten mva) fra bankkontoen, føres 1 000 kr til debet på 6300 Leie av lokaler og 1 000 kr til kredit på 1920 Bankinnskudd.",
    kategori: "grunnleggende",
    appPath: "/manuelt-bilag/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "dobbel-bokforing",
    begrep: "Dobbel bokføring",
    definisjon: "Grunnprinsippet i alt norsk regnskap: hver økonomisk hendelse føres på minst to kontoer med lik sum i debet og kredit, slik at balansen alltid går opp.",
    metaBeskrivelse: "Dobbel bokføring: Grunnprinsippet i norsk regnskap der hver hendelse føres på minst to kontoer med lik sum i debet og kredit. Regler og eksempel.",
    eksempel: "En utsendt faktura øker både salgsinntekten på 3000 (kredit) og det kunden skylder deg på 1500 Kundefordringer (debet).",
    kategori: "grunnleggende",
    appPath: "/bilag/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "bilag",
    begrep: "Bilag",
    definisjon: "Dokumentasjonen som beviser en transaksjon i regnskapet, for eksempel en kvittering, faktura, bankutskrift eller lønnsslipp. Etter bokføringsloven må primærdokumentasjon oppbevares i fem år, og bokførte bilag kan ikke slettes, bare reverseres.",
    eksempel: "PDF-fakturaen du laster opp på /kontantstrom/ eller mottar som EHF på /innkommende/ lagres fast sammen med bilagsnummeret.",
    kategori: "grunnleggende",
    appPath: "/bilag/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "hovedbok",
    begrep: "Hovedbok",
    definisjon: "En samlet oversikt over alle bokførte bilagslinjer sortert per regnskapskonto, med inngående balanse, bevegelser og utgående saldo.",
    eksempel: "Vil du se alt som er ført på 6810 Datakostnad i år, åpner du hovedboken på /regnskap/ eller filtrerer på kontoen under /bilag/.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "saldobalanse",
    begrep: "Saldobalanse",
    definisjon: "En tabell som viser alle kontoer i regnskapet med inngående saldo, endring i perioden og utgående saldo. Brukes ofte til kontroll og ved bytte av regnskapsprogram.",
    eksempel: "På /regnskap/ kan du eksportere saldobalansen til PDF eller Excel CSV, og på /inngaende-balanse/ kan du importere en saldobalanse fra forrige program.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "resultatregnskap",
    begrep: "Resultatregnskap",
    definisjon: "Oversikten over alle inntekter (kontoklasse 3 og 8) minus alle kostnader (kontoklasse 4 til 8) i en periode. Viser om bedriften går med overskudd eller underskudd.",
    eksempel: "Har du 800 000 kr i inntekter og 550 000 kr i kostnader, viser resultatregnskapet et resultat før skatt på 250 000 kr.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "balanse",
    begrep: "Balanse",
    definisjon: "Et øyeblikksbilde på en bestemt dato av hva bedriften eier (eiendeler, klasse 1) og hvordan det er finansiert (egenkapital og gjeld, klasse 2). Summen av eiendeler er alltid lik egenkapital pluss gjeld.",
    eksempel: "Per 31. desember viser balansen bankinnskudd, utestående kundefordringer, utstyr, leverandørgjeld, skyldig mva og opptjent egenkapital.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "egenkapital",
    begrep: "Egenkapital",
    definisjon: "Verdien som tilhører eierne etter at all gjeld er trukket fra eiendelene. Består typisk av innskutt kapital (aksjekapital 2000) og opptjent egenkapital (2050).",
    eksempel: "Starter du et AS med 30 000 kr i aksjekapital og får 100 000 kr i overskudd etter skatt uten utbytte, øker egenkapitalen til 130 000 kr.",
    kategori: "grunnleggende",
    appPath: "/arsavslutning/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "eiendeler",
    begrep: "Eiendeler (aktiva)",
    definisjon: "Alt av verdi bedriften eier eller har til gode (kontoklasse 1): penger i banken, kundefordringer, varelager, maskiner og bygninger.",
    eksempel: "Konto 1920 Bankinnskudd, 1500 Kundefordringer og 1250 Inventar og utstyr er alle eiendeler.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "gjeld",
    begrep: "Gjeld (passiva)",
    definisjon: "Alt bedriften skylder andre (kontoklasse 2 fra 2100 til 2999): banklån, ubetalte leverandørfakturaer, skyldig mva, forskuddstrekk og feriepenger.",
    eksempel: "Konto 2400 Leverandørgjeld og 2740 Oppgjørskonto merverdiavgift viser hva som forfaller til leverandører og Skatteetaten.",
    kategori: "grunnleggende",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "omlops-og-anleggsmidler",
    begrep: "Omløpsmidler og anleggsmidler",
    definisjon: "Anleggsmidler er varige eiendeler til bruk i driften (maskiner, biler, bygg). Omløpsmidler er eiendeler som omsettes raskt, som bankinnskudd, kundefordringer og varelager.",
    eksempel: "En varebil som skal brukes i fem år er et anleggsmiddel på 1230, mens pengene på driftskonto 1920 er et omløpsmiddel.",
    kategori: "grunnleggende",
    appPath: "/anlegg/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "mva",
    begrep: "Merverdiavgift (MVA)",
    definisjon: "En statlig forbruksavgift på de fleste varer og tjenester (25 % alminnelig sats, 15 % næringsmidler, 12 % persontransport og overnatting). Bedrifter må registrere seg i Merverdiavgiftsregisteret når avgiftspliktig omsetning passerer 50 000 kr i løpet av 12 måneder.",
    eksempel: "En konsulent fakturerer 10 000 kr + 25 % mva (2 500 kr) = 12 500 kr totalt. De 2 500 kr er statens penger, ikke bedriftens inntekt.",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "mva-grense",
    begrep: "MVA-grense og mva-registrering (50 000 kr)",
    definisjon: "Ordinær registreringsgrense i Merverdiavgiftsregisteret er 50 000 kr i avgiftspliktig omsetning (eks. mva) i løpet av en rullerende 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner). Beløpsgrensen på 250 000 kr (inkl. mva) gjelder kun forhåndsregistrering ved betydelige anskaffelser før 50 000 kr er nådd, ikke den ordinære mva-grensen.",
    eksempel: "Når omsetningen passerer 50 000 kr innen 12 måneder, registrerer du virksomheten hos Skatteetaten, etterfakturerer mva på fakturaen som krysset grensen og setter «Mva-registrert fra» på /mva/.",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "utgaende-mva",
    begrep: "Utgående mva",
    definisjon: "Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. Bokføres på konto 2700 som gjeld til staten fram til mva-oppgjøret.",
    eksempel: "Utsteder du en faktura på 12 500 kr inkl. 25 % mva, bokføres 10 000 kr som salgsinntekt (3000) og 2 500 kr som utgående mva (2700).",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "inngaende-mva",
    begrep: "Inngående mva",
    definisjon: "Merverdiavgiften du betaler når du kjøper varer og tjenester til avgiftspliktig drift. Bokføres på konto 2710 og trekkes fra utgående mva i mva-meldingen.",
    eksempel: "Kjøper du kontorrekvisita for 1 250 kr inkl. mva, er 1 000 kr kostnad (6800) og 250 kr inngående mva (2710) som du får fradrag for.",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "omvendt-avgiftsplikt",
    begrep: "Omvendt avgiftsplikt (snudd avregning)",
    definisjon: "Ordning der det er kjøperen, ikke selgeren, som beregner og rapporterer mva. Brukes ved kjøp av tjenester fra utlandet (kode 86/87) og ved import av varer (kode 81/83).",
    eksempel: "En faktura fra Google Ads på 4 000 kr uten mva føres med kode 86: Myntos beregner 1 000 kr i både utgående (2700) og inngående (2710) mva slik at det går i null.",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "mva-melding",
    begrep: "Mva-melding",
    definisjon: "Oppgaven du sender til Skatteetaten hver termin (normalt annenhver måned) som viser utgående mva minus inngående mva. Differansen betales inn eller utbetales til gode.",
    eksempel: "På /mva/ ser du tallene for hver termin, kontrollerer meldingen hos Skatteetaten og sender den inn med ID-porten.",
    kategori: "mva",
    appPath: "/mva/",
    funksjonLenke: "/funksjoner/#mva",
  },
  {
    slug: "kontoplan-ns4102",
    begrep: "Kontoplan og NS 4102",
    definisjon: "Den norske standarden for firesifrede regnskapskontoer. Første siffer angir kontoklasse: 1 eiendeler, 2 egenkapital og gjeld, 3 inntekter, 4 varekostnad, 5 lønn, 6-7 andre driftskostnader og 8 finans/skatt.",
    eksempel: "På /kontoplan/ kan du se alle kontoene i bedriften din, legge til nye og velge hvilken post i næringsspesifikasjonen hver konto hører til.",
    kategori: "grunnleggende",
    appPath: "/kontoplan/",
    funksjonLenke: "/kontohjelp/",
  },
  {
    slug: "reskontro",
    begrep: "Reskontro (kunde- og leverandørspesifikasjon)",
    definisjon: "Underregnskap som viser saldo og åpne poster per enkelt kunde (mot 1500) eller leverandør (mot 2400). Påkrevd etter bokføringsloven når du selger eller kjøper på kreditt.",
    eksempel: "På /regnskap/ finner du aldersfordelt kunde- og leverandørspesifikasjon som viser hvilke fakturaer som har forfalt med 30, 60 eller 90 dager.",
    kategori: "faktura-bank",
    appPath: "/regnskap/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "kundefordringer",
    begrep: "Kundefordringer",
    definisjon: "Penger kunder skylder deg for utstedte fakturaer som ennå ikke er betalt. Føres på konto 1500 og går ned når kunden betaler.",
    eksempel: "Når du utsteder en faktura på /faktura/, øker 1500 Kundefordringer til betalingen registreres eller matches i bankavstemmingen.",
    kategori: "faktura-bank",
    appPath: "/faktura/",
    funksjonLenke: "/funksjoner/#faktura",
  },
  {
    slug: "leverandorgjeld",
    begrep: "Leverandørgjeld",
    definisjon: "Penger bedriften skylder leverandører for mottatte fakturaer som ennå ikke er betalt. Føres på konto 2400 fram til forfall og betaling.",
    eksempel: "En mottatt EHF-faktura på /innkommende/ eller en registrert regning på /leverandorfaktura/ legger seg på 2400 til du betaler den.",
    kategori: "faktura-bank",
    appPath: "/leverandorfaktura/",
    funksjonLenke: "/funksjoner/#faktura",
  },
  {
    slug: "kreditnota",
    begrep: "Kreditnota",
    definisjon: "En negativ faktura som helt eller delvis opphever en allerede utstedt faktura. Etter bokføringsforskriften kan en utstedt faktura aldri endres eller slettes; feil må alltid rettes med kreditnota.",
    eksempel: "Skrev du feil beløp på faktura 1042, lager du en kreditnota fra fakturaen på /faktura/ og utsteder deretter en ny, riktig faktura.",
    kategori: "faktura-bank",
    appPath: "/faktura/",
    funksjonLenke: "/funksjoner/#faktura",
  },
  {
    slug: "ehf-og-peppol",
    begrep: "EHF og Peppol",
    definisjon: "Elektronisk handelsformat (EHF) er den norske standarden for maskinlesbare fakturaer sendt over Peppol-nettverket, rett fra ett regnskapsprogram til et annet uten PDF og manuell punching.",
    metaBeskrivelse: "EHF og Peppol: Norsk standard for maskinlesbare fakturaer sendt rett mellom regnskapsprogrammer uten PDF. Slik fungerer det gratis i Myntos.",
    eksempel: "Slår du på e-faktura på /organisasjon/, mottar du leverandørfakturaer rett i /innkommende/ og kan sende EHF med ett klikk fra /faktura/.",
    kategori: "faktura-bank",
    appPath: "/innkommende/",
    funksjonLenke: "/funksjoner/#faktura",
  },
  {
    slug: "periodisering",
    begrep: "Periodisering",
    definisjon: "Å fordele en inntekt eller kostnad over de månedene den faktisk gjelder, i stedet for at hele beløpet belaster måneden fakturaen ble betalt.",
    eksempel: "Betaler du 24 000 kr i årsforsikring 1. oktober, fordeler /periodisering/ 2 000 kr per måned slik at 6 000 kr tilhører i år og 18 000 kr forskyves til neste år.",
    kategori: "grunnleggende",
    appPath: "/periodisering/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "aktivering",
    begrep: "Aktivering",
    definisjon: "Å føre et større innkjøp som en eiendel i balansen i stedet for å kostnadsføre hele beløpet i kjøpsåret. Påkrevd skattemessig for varige driftsmidler fra 30 000 kr med levetid på minst tre år.",
    eksempel: "En ny maskin til 60 000 kr aktiveres på konto 1250 og registreres i /anlegg/ for årlig avskrivning.",
    kategori: "grunnleggende",
    appPath: "/anlegg/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "avskrivning",
    begrep: "Avskrivning og saldoavskrivning",
    definisjon: "Den årlige verdireduksjonen på aktiverte driftsmidler, som føres som kostnad i resultatregnskapet. Skattemessig beregnes avskrivningen som en fast prosent av gjenstående saldo i hver saldogruppe (for eksempel 30 % i gruppe a, 20 % i d).",
    eksempel: "En datamaskin til 40 000 kr i saldogruppe a (30 %) avskrives med 12 000 kr år 1, slik at 28 000 kr står igjen på balansen til år 2.",
    kategori: "grunnleggende",
    appPath: "/anlegg/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "inngaende-balanse",
    begrep: "Inngående balanse (IB)",
    definisjon: "Startverdiene på balansekontoene (klasse 1 og 2) den første dagen i regnskapsåret. Skal alltid være identisk med utgående balanse (UB) fra forrige år.",
    eksempel: "Bytter du fra et annet regnskapsprogram, legger du inn IB på /inngaende-balanse/ eller laster opp SAF-T-filene på /tidligere-program/.",
    kategori: "grunnleggende",
    appPath: "/inngaende-balanse/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "arsavslutning",
    begrep: "Årsavslutning",
    definisjon: "Prosessen der du avslutter et regnskapsår: beregner skatt (AS), disponerer årsresultatet mot egenkapitalen og låser året slik at tallene blir klare for skattemelding og årsregnskap.",
    metaBeskrivelse: "Årsavslutning: Slik avslutter du regnskapsåret med skatt, resultatdisponering og låsing før skattemelding og årsregnskap. Regler og eksempel.",
    eksempel: "På /arsavslutning/ ser du foreløpig resultat, legger inn skatt og avslutter året med ett lukkebilag.",
    kategori: "arsoppgjor",
    appPath: "/arsavslutning/",
    funksjonLenke: "/funksjoner/#arsoppgjor",
  },
  {
    slug: "skattemelding-naeringsspesifikasjon",
    begrep: "Skattemelding og næringsspesifikasjon",
    definisjon: "Årlig innrapportering til Skatteetaten innen 31. mai. Næringsspesifikasjonen oversetter kontoplanen din til Skatteetatens standardposter for resultat, balanse og skatteberegning.",
    eksempel: "Når året er lukket på /arsavslutning/, bygger /skattemelding/ hele meldingen for både AS og ENK og sender den direkte via Altinn.",
    kategori: "arsoppgjor",
    appPath: "/skattemelding/",
    funksjonLenke: "/funksjoner/#skattemelding",
  },
  {
    slug: "arsregnskap",
    begrep: "Årsregnskap (RR-0002)",
    definisjon: "Offentlig regnskap som alle aksjeselskaper (AS) må sende inn til Regnskapsregisteret i Brønnøysund innen 31. juli. Inneholder resultatregnskap, balanse og obligatoriske noter.",
    eksempel: "På /aarsregnskap/ genererer Myntos noter for små foretak, styre- og generalforsamlingsprotokoll og sender RR-0002 via Altinn 3.",
    kategori: "arsoppgjor",
    appPath: "/aarsregnskap/",
    funksjonLenke: "/funksjoner/#aarsregnskap",
  },
  {
    slug: "aksjonaerregisteroppgaven",
    begrep: "Aksjonærregisteroppgaven (RF-1086)",
    definisjon: "Årlig oppgave alle norske AS må levere til Skatteetaten innen 31. januar. Viser hvem som eier aksjene, eventuelle kjøp/salg og utbetalt utbytte i løpet av året.",
    eksempel: "Oppdater aksjeeierboken på /aksjonaer/ og send inn RF-1086 direkte fra Myntos via Altinn 3 systembruker.",
    kategori: "arsoppgjor",
    appPath: "/aksjonaer/",
    funksjonLenke: "/funksjoner/#aksjonaer",
  },
  {
    slug: "saft",
    begrep: "SAF-T Financial",
    definisjon: "Standard Audit File for Tax: lovpålagt XML-format for eksport av regnskapsdata i Norge. Brukes både ved kontroll fra Skatteetaten og når du flytter regnskapet mellom programmer.",
    eksempel: "På /saft/ kan du kontrollere og eksportere gyldig SAF-T v1.30 eller v1.40 når som helst.",
    kategori: "arsoppgjor",
    appPath: "/saft/",
    funksjonLenke: "/funksjoner/#saft",
  },
  {
    slug: "bankavstemming",
    begrep: "Bankavstemming",
    definisjon: "Kontrollen som sikrer at hver eneste transaksjon på bankutskriften stemmer overens med det som er bokført på bankkonto 1920 i regnskapet, krone for krone.",
    metaBeskrivelse: "Bankavstemming: Kontrollen som sikrer at hver transaksjon i banken stemmer med bokført bankkonto 1920, krone for krone. Regler og eksempel.",
    eksempel: "Last opp en camt.053-fil fra nettbanken på /bank/ for å koble banklinjer til bilag, fakturaer og regler.",
    kategori: "faktura-bank",
    appPath: "/bank/",
    funksjonLenke: "/funksjoner/#bank",
  },
  {
    slug: "a-melding",
    begrep: "A-melding",
    definisjon: "Månedlig rapport til Skatteetaten, NAV og SSB med opplysninger om lønn, arbeidsforhold, forskuddstrekk og arbeidsgiveravgift. Fristen er den 5. i måneden etter lønnsutbetalingen.",
    eksempel: "Etter lønnskjøring på /lonn/ sender du a-melding (A02) direkte på /amelding/ og får tilbakebetaling/KID i A03.",
    kategori: "lonn",
    appPath: "/amelding/",
    funksjonLenke: "/funksjoner/#lonn",
  },
  {
    slug: "arbeidsgiveravgift",
    begrep: "Arbeidsgiveravgift (AGA)",
    definisjon: "Avgift arbeidsgiver betaler til folketrygden på lønn, feriepenger og pensjon. Satsen avhenger av hvilken sone kommunen bedriften ligger i (fra 0 % i sone 5 til 14,1 % i sone 1).",
    eksempel: "Med 50 000 kr i bruttolønn i sone 1 (14,1 %) beregner Myntos 7 050 kr i arbeidsgiveravgift på 5400 / 2770.",
    kategori: "lonn",
    appPath: "/lonn/",
    funksjonLenke: "/funksjoner/#lonn",
  },
  {
    slug: "forskuddstrekk",
    begrep: "Forskuddstrekk",
    definisjon: "Skatten arbeidsgiver trekker fra den ansattes bruttolønn etter skattekortet og betaler videre til Skatteetaten. Fra 1. januar 2026 er skattetrekkskonto (1950) avskaffet: trekket betales direkte til Skatteetaten senest første virkedag etter lønnsutbetaling.",
    eksempel: "Trukket skatt bokføres som kortsiktig gjeld på 2600 Forskuddstrekk fram til den betales til Skatteetatens konto 7694 05 24802.",
    kategori: "lonn",
    appPath: "/lonn/",
    funksjonLenke: "/funksjoner/#lonn",
  },
  {
    slug: "feriepenger",
    begrep: "Feriepenger",
    definisjon: "Lovpålagt oppsparing til ferie på minst 10,2 % (eller 12 % ved fem ukers ferie) av feriepengegrunnlaget fra året før. Kostnadsføres og avsettes løpende på 5020 / 2940 ved hver lønnskjøring.",
    eksempel: "En ansatt som tjener 500 000 kr i år opptjener 51 000 kr (10,2 %) eller 60 000 kr (12 %) i feriepenger til neste år.",
    kategori: "lonn",
    appPath: "/lonn/",
    funksjonLenke: "/funksjoner/#lonn",
  },
  {
    slug: "otp",
    begrep: "Obligatorisk tjenestepensjon (OTP)",
    definisjon: "Lovpålagt pensjonssparing arbeidsgiver betaler for ansatte (minst 2 % av lønn fra første krone for foretak som omfattes av OTP-loven). Bokføres på 5940.",
    metaBeskrivelse: "Obligatorisk tjenestepensjon (OTP): Lovpålagt pensjonssparing arbeidsgiver betaler for ansatte (minst 2 % av lønn). Regler, satser og eksempel.",
    eksempel: "Har bedriften ansatte som utløser OTP-plikt, settes prosentsatsen på /lonn/ slik at pensjon og AGA på pensjon føres automatisk.",
    kategori: "lonn",
    appPath: "/lonn/",
    funksjonLenke: "/funksjoner/#lonn",
  },
  {
    slug: "representasjon",
    begrep: "Representasjon",
    definisjon: "Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften (kunder, leverandører, forretningsforbindelser), typisk mat og drikke på restaurant. Som hovedregel uten skattefradrag og alltid uten mva-fradrag.",
    metaBeskrivelse: "Representasjon: Utgifter til kunder og forretningsforbindelser, som mat og drikke på restaurant. Slik fører du det og reglene for fradrag.",
    eksempel: "En kundemiddag på 2 400 kr med vin føres på 7360 med mva-kode 0 og deltakerliste på bilaget.",
    kategori: "grunnleggende",
    appPath: "/kontantstrom/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "periodelas",
    begrep: "Periodelås",
    definisjon: "En lås du setter på en avsluttet måned (for eksempel etter bankavstemming eller mva-termin) slik at ingen ved et uhell kan bokføre eller endre bilag bakover i tid.",
    metaBeskrivelse: "Periodelås: Låser avsluttede måneder etter bankavstemming eller mva-termin så ingen endrer bilag bakover i tid. Regler og eksempel i Myntos.",
    eksempel: "På /perioder/ kan administrator, regnskapsfører eller eier låse avstemte måneder og inspisere den kronologiske hendelsesloggen.",
    kategori: "grunnleggende",
    appPath: "/perioder/",
    funksjonLenke: "/funksjoner/#kontantstrom",
  },
  {
    slug: "likviditet",
    begrep: "Likviditet og kontantstrøm",
    definisjon: "Bedriftens evne til å betale regninger etter hvert som de forfaller. Godt overskudd i resultatregnskapet betyr ikke automatisk penger på konto hvis kundene betaler sent eller du har mye bundet i varelager.",
    eksempel: "På oversikten (/) og /analyse/ ser du både kontantstrøm (inn og ut av banken) og driftsresultat side ved side.",
    kategori: "grunnleggende",
    appPath: "/analyse/",
    funksjonLenke: "/funksjoner/#analyse",
  },
];

/**
 * Velger opptil `limit` beslektede begreper i samme kategori ved syklisk rotasjon
 * rundt gjeldende begrep, slik at hvert enkelt av de 41 oppslagsordene får jevn
 * intern lenking (ikke bare de første seks i hver kategori).
 */
export function ordbokRelaterte(begrep: OrdbokBegrep, limit = 6): OrdbokBegrep[] {
  const sameCategory = ordbokBegreper.filter((b) => b.kategori === begrep.kategori);
  const idx = sameCategory.findIndex((b) => b.slug === begrep.slug);
  if (idx === -1 || sameCategory.length <= 1) return [];
  const count = Math.min(limit, sameCategory.length - 1);
  const out: OrdbokBegrep[] = [];
  for (let offset = 1; offset <= count; offset++) {
    out.push(sameCategory[(idx + offset) % sameCategory.length]);
  }
  return out;
}

/** Bygger en tydelig og unik sidetittel under 70 tegn for hvert begrep i ordboken. */
export function ordbokSideTittel(b: OrdbokBegrep): string {
  const longTitle = `${b.begrep}: enkelt forklart med eksempel | Myntos`;
  if (longTitle.length <= 70) return longTitle;
  const mediumTitle = `${b.begrep}: forklaring og eksempel | Myntos`;
  if (mediumTitle.length <= 70) return mediumTitle;
  const shortTitle = `${b.begrep} – regnskapsordbok | Myntos`;
  if (shortTitle.length <= 70) return shortTitle;
  return `${b.begrep} | Myntos`;
}

/** Lager en unik, konsis meta description under 170 tegn uten avkuttede setninger der første setning får plass. */
export function ordbokMetaBeskrivelse(b: OrdbokBegrep): string {
  if (b.metaBeskrivelse) return b.metaBeskrivelse;
  const prefix = `${b.begrep}: `;
  const maxLen = 165;
  const tail = " Forklaring, regler og eksempel.";
  const full = `${prefix}${b.definisjon}`;
  if (full.length <= maxLen) {
    return full.length + tail.length <= maxLen ? `${full}${tail}` : full;
  }
  const firstSentenceMatch = b.definisjon.match(/^[^.!?]+[.!?]/);
  if (firstSentenceMatch !== null) {
    const first = `${prefix}${firstSentenceMatch[0].trim()}`;
    if (first.length <= maxLen) {
      return first.length + tail.length <= maxLen ? `${first}${tail}` : first;
    }
  }
  const cut = full.slice(0, maxLen - 1);
  const space = cut.lastIndexOf(" ");
  const trimmed = (space > prefix.length + 20 ? cut.slice(0, space) : cut).replace(/[,;:\-–]+$/, "");
  return `${trimmed}…`;
}
