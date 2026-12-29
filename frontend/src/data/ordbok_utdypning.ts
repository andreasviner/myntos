/**
 * Utdypende, begrepsspesifikk veiledning for hver av de 41 sidene i
 * /ordbok/<slug>/.
 *
 * Erstatter gjentatt standardtekst med konkrete norske regler, vanlige feil,
 * relevante NS 4102-kontoer og en spesifikk forklaring av hvordan oppgaven
 * løses gratis i Myntos. Holdes i en egen modul slik at `data/ordbok.ts`
 * forblir en ren synk mot `backend/src/myntos/domain/kontohjelp/catalogue.py`.
 */

export interface OrdbokUtdypning {
  regler: string;
  tips: string;
  iMyntos: string;
  kontoer?: readonly string[];
  ekstraLenke?: { tekst: string; href: string };
}

export const ordbokUtdypning: Readonly<Record<string, OrdbokUtdypning>> = {
  'debet-og-kredit': {
    regler:
      'Bokføringsloven krever at hvert bilag føres etter prinsippet om dobbel bokføring, slik at summen av debet alltid er lik summen av kredit. Utgifter og eiendeler føres normalt til debet når de øker, mens inntekter, gjeld og egenkapital øker på kredit.',
    tips:
      'Hvis bankinnskuddet (1920) øker, skal 1920 på debet; går penger ut av banken, skal 1920 på kredit. Det er den raskeste kontrollen når du er usikker på fortegnet i et manuelt bilag.',
    iMyntos:
      'I Myntos velger du bare betalingstype på kontantstrømmen, så bygges debet- og kreditlinjene automatisk i bakgrunnen. Trenger du å føre debet og kredit direkte, har du fullt manuelt bilag med balansesjekk til 0 kr.',
    kontoer: ['1920 Bankinnskudd', '3000 Salgsinntekt', '6300 Leie av lokaler'],
    ekstraLenke: { tekst: 'Søk etter riktig NS 4102-konto i Kontohjelp', href: '/kontohjelp/' },
  },
  'dobbel-bokforing': {
    regler:
      'Alle bokføringspliktige virksomheter i Norge må føre regnskapet med dobbel bokføring, som sikrer full sporbarhet mellom resultatregnskap og balanse og forhindrer ensidige feilføringer.',
    tips:
      'Et enkelt regneark uten motkonto fanger sjelden opp manglende mva eller åpne fordringer. Med et ekte regnskapsprogram får du automatisk dobbel bokføring selv når du bare registrerer en kvittering.',
    iMyntos:
      'Myntos fører ekte dobbel bokføring etter NS 4102 på hvert eneste bilag, faktura, lønnskjøring og mva-oppgjør til 0 kr for alltid, med uforanderlige bilag og rettelse via motpostering.',
    kontoer: ['1500 Kundefordringer', '1920 Bankinnskudd', '2400 Leverandørgjeld'],
    ekstraLenke: { tekst: 'Se hvordan Myntos fører bilag gratis', href: '/gratis-regnskapsprogram/' },
  },
  bilag: {
    regler:
      'Etter bokføringsloven § 13 skal primærdokumentasjon (fakturaer, kvitteringer, bankbilag og lønnsslipper) oppbevares ordnet og sikret mot endring i minst fem år etter regnskapsårets slutt.',
    tips:
      'En kortterminal-slipp alene er sjelden nok som bilag: kvitteringen må vise selger, dato, hva som er kjøpt, beløp og spesifisert merverdiavgift. Ta bilde med en gang før termopapiret falmer.',
    iMyntos:
      'Bilagsarkivet i Myntos er append-only med SHA-256-sjekksum og lagres i EU/EØS til 0 kr uten bilagsgrense. Innebygd KI «Lite» leser kvitteringer og PDF-er og foreslår mva og konto før du bekrefter.',
    kontoer: ['1920 Bankinnskudd', '2400 Leverandørgjeld', '6800 Kontorrekvisita'],
    ekstraLenke: { tekst: 'Les om bilag og kontantstrøm i Myntos', href: '/funksjoner/#kontantstrom' },
  },
  hovedbok: {
    regler:
      'Bokføringsloven § 5 krever at regnskapet kan skrive ut fullstendig kontospesifikasjon (hovedbok) som viser inngående saldo, alle enkelttransaksjoner med bilagsnummer og dato, og utgående saldo per konto.',
    tips:
      'Når et tall i resultatregnskapet ser rart ut, klikk deg alltid ned i hovedboken for den kontoen. Der oppdager du raskt om et bilag har havnet på feil dato, dobbelt eller med feil mva-kode.',
    iMyntos:
      'Under Regnskap i Myntos får du full hovedbok med filtrering på konto, periode og avdeling, pluss eksport til PDF, Excel/CSV og SAF-T v1.30/v1.40 til 0 kr.',
    kontoer: ['1000–1999 Eiendeler', '2000–2999 Egenkapital og gjeld', '3000–8999 Resultat'],
  },
  saldobalanse: {
    regler:
      'Saldobalansen (ofte kalt saldoutskrift per konto) oppsummerer alle aktive regnskapskontoer for en periode og skal alltid gå i null totalt (sum debet lik sum kredit). Den danner grunnlaget for både resultat, balanse og inngående balanse ved programbytte.',
    tips:
      'Sjekk alltid saldobalansen før årsavslutning: se etter unormale minustall på bankkonto, åpne interimskontoer eller gamle saldoer på 2740 Oppgjørskonto mva som burde vært nullstilt.',
    iMyntos:
      'Myntos genererer saldobalanse i sanntid med eksport til PDF og Excel/CSV, og lar deg importere saldobalanse eller komplette SAF-T-filer fra tidligere regnskapsprogram gratis.',
    kontoer: ['1920 Bankinnskudd', '2050 Annen egenkapital', '2740 Oppgjørskonto mva'],
    ekstraLenke: { tekst: 'Se flytteguidene fra andre programmer', href: '/kom-i-gang/' },
  },
  resultatregnskap: {
    regler:
      'Resultatregnskapet viser inntekter og kostnader opptjent og påløpt i perioden (regnskapsprinsippet), ikke nødvendigvis når pengene kom inn eller ut av banken. Alle aksjeselskaper må sende resultatregnskapet inn med årsregnskapet (RR-0002).',
    tips:
      'Husk at nedbetaling av låneavdrag og kjøp av varige driftsmidler over 30 000 kr påvirker balansen, ikke resultatregnskapet direkte. Det er derfor overskudd og bankkonto sjelden viser samme beløp.',
    iMyntos:
      'Myntos viser oppdatert resultatregnskap per måned, kvartal eller år med sammenligning mot fjoråret og budsjett, og overfører tallene direkte til skattemelding og årsregnskap til 0 kr.',
    kontoer: ['3000–3999 Driftsinntekter', '4000–7999 Driftskostnader', '8000–8999 Finans og skatt'],
  },
  balanse: {
    regler:
      'Balansen viser selskapets finansielle stilling på balansedagen (normalt 31. desember) og følger regnskapsligningen Eiendeler = Egenkapital + Gjeld. For aksjeselskaper inngår balansen i det offentlige årsregnskapet til Brønnøysundregistrene.',
    tips:
      'Avstem alltid hver eneste balansekonto ved årsslutt: bank (1920) mot årsoppgave, kundefordringer (1500) og leverandørgjeld (2400) mot reskontro, og lån (2220) mot bankens årsoppgave.',
    iMyntos:
      'I Myntos oppdateres balansen ved hvert bokført bilag og kontrolleres mot skattemelding og årsregnskap (RR-0002) automatisk, helt gratis for både AS, ENK og holdingselskaper.',
    kontoer: ['1500 Kundefordringer', '1920 Bankinnskudd', '2000 Aksjekapital', '2400 Leverandørgjeld'],
    ekstraLenke: { tekst: 'Gratis regnskapsprogram for AS', href: '/regnskapsprogram/as/' },
  },
  egenkapital: {
    regler:
      'Et aksjeselskap må ha minst 30 000 kr i aksjekapital ved stiftelse, og aksjeloven § 3-4 krever at selskapet til enhver tid har forsvarlig egenkapital og likviditet. Dersom egenkapitalen blir tapt, har styret handleplikt etter § 3-5.',
    tips:
      'I et enkeltpersonforetak (ENK / enkeltmannsforetak) finnes ikke aksjekapital: eierens innskudd og private uttak føres direkte mot egenkapitalkontoer i 2055/2060-serien.',
    iMyntos:
      'Myntos håndterer både AS-egenkapital (aksjekapital, overkurs, utbytte og disponering i årsavslutningen) og ENK-egenkapital (privatuttak og innskudd) automatisk til 0 kr.',
    kontoer: ['2000 Aksjekapital', '2050 Annen egenkapital', '2060 Privatuttak (ENK)'],
    ekstraLenke: { tekst: 'Sammenlign lønn og utbytte i kalkulatoren', href: '/kalkulator/utbytte-vs-lonn/' },
  },
  eiendeler: {
    regler:
      'Eiendeler (aktiva) skal klassifiseres i balansen som enten anleggsmidler (til varig eie eller bruk) eller omløpsmidler (kontanter, fordringer og varelager). Regnskapsloven krever at eiendeler verdsettes forsiktig og nedskrives ved varig verdifall.',
    tips:
      'Hold bankkontoen til bedriften (1920) strengt atskilt fra privatkontoen din. Blandet privat- og bedriftskonto gjør bankavstemmingen tidkrevende og skaper rot i eiendelene.',
    iMyntos:
      'Myntos holder oversikt over bankkontoer, kundefordringer, varelager, verdipapirer og anleggsmidler i samme balanse og bygger notene til årsregnskapet automatisk til 0 kr.',
    kontoer: ['1250 Inventar og utstyr', '1460 Varelager', '1500 Kundefordringer', '1920 Bankinnskudd'],
  },
  gjeld: {
    regler:
      'Gjeld (passiva) deles i langsiktig gjeld (forfall mer enn ett år frem, som banklån) og kortsiktig gjeld (leverandørgjeld, skyldig mva, forskuddstrekk, arbeidsgiveravgift og feriepenger).',
    tips:
      'Betal forskuddstrekk og skyldig mva i tide: dette er betrodde midler til staten, ikke driftskapital. Sett gjerne av mva og skatt på egen sparekonto i banken etter hver innbetaling.',
    iMyntos:
      'Myntos beregner skyldig mva, forskuddstrekk, arbeidsgiveravgift, feriepenger og betalbare leverandørfakturaer fortløpende, og varsler om kommende forfall på oversikten til 0 kr.',
    kontoer: ['2220 Gjeld til kredittinstitusjoner', '2400 Leverandørgjeld', '2600 Forskuddstrekk', '2740 Oppgjørskonto mva'],
  },
  'omlops-og-anleggsmidler': {
    regler:
      'Skillet mellom omløpsmidler og anleggsmidler følger regnskapsloven § 5-1: eiendeler bestemt til varig eie eller bruk er anleggsmidler (avskrives over levetiden), mens øvrige eiendeler er omløpsmidler.',
    tips:
      'Et innkjøp under 30 000 kr (eks. mva) eller med levetid under tre år kan normalt kostnadsføres direkte i kjøpsåret i stedet for å føres som anleggsmiddel.',
    iMyntos:
      'I Myntos registrerer du varige driftsmidler i anleggsregisteret med saldoavskrivning, mens bank, varelager og kundefordringer følges automatisk som omløpsmidler til 0 kr.',
    kontoer: ['1200 Maskiner og anlegg', '1230 Biler', '1280 Kontormaskiner', '1500 Kundefordringer'],
  },
  mva: {
    regler:
      'Merverdiavgiftsloven fastsetter 25 % som alminnelig sats (mva-kode 1 og 3), 15 % på næringsmidler (11 og 31) og 12 % på persontransport, overnatting og kinobilletter (13 og 33). Fritatt, unntatt og utenlandsk mva føres med egne mva-koder (blant annet 0, 5, 6, 81 og 86).',
    tips:
      'Legg aldri mva på en faktura før bedriften faktisk er registrert i Merverdiavgiftsregisteret (eller har nådd grensen på 50 000 kr). Før registrering har du heller ikke fradrag for inngående mva på kjøp.',
    iMyntos:
      'Myntos har datostyrte SAF-T mva-koder som låses på bilagslinjen, regner ut netto mva automatisk og leverer mva-meldingen direkte til Skatteetaten via Altinn til 0 kr.',
    kontoer: ['2700 Utgående mva', '2710 Inngående mva', '2740 Oppgjørskonto mva'],
    ekstraLenke: { tekst: 'Beregn mva raskt i vår gratis MVA-kalkulator', href: '/kalkulator/mva/' },
  },
  'mva-grense': {
    regler:
      'Du blir mva-pliktig idet avgiftspliktig omsetning overstiger 50 000 kr (eks. mva) innenfor en rullerende 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner). Grensen gjelder ikke kalenderår alene, men løpende 12 måneder.',
    tips:
      'Når du utsteder fakturaen som passerer 50 000 kr, skal denne fakturaen egentlig ha mva. Fordi registreringen tar litt tid, sender du først faktura uten mva med merknad om etterfakturering, og sender en egen mva-faktura straks registreringen er godkjent.',
    iMyntos:
      'Myntos overvåker rullerende 12-måneders avgiftspliktig omsetning, varsler når du nærmer deg 50 000 kr og har egen veileder for mva-registrering, tilbakegående avgiftsoppgjør og etterfakturering til 0 kr.',
    kontoer: ['3000 Salgsinntekt avgiftspliktig', '3100 Salgsinntekt avgiftsfri', '2700 Utgående mva'],
    ekstraLenke: { tekst: 'Gratis regnskapsprogram for ENK (enkeltmannsforetak)', href: '/regnskapsprogram/enk/' },
  },
  'utgaende-mva': {
    regler:
      'Utgående mva skal beregnes på alt avgiftspliktig salg av varer og tjenester i Norge og spesifiseres med sats og beløp på salgsdokumentet etter bokføringsforskriften § 5-1-1.',
    tips:
      'Husk at utgående mva aldri er en del av bedriftens resultat: når du priser tjenestene dine eller regner på marginer, skal du alltid regne på beløpet eks. mva.',
    iMyntos:
      'Når selskapet er mva-registrert, beregner Myntos utgående mva per fakturalinje, kontrollerer salgsdokumentet mot § 5-1 og fører beløpet rett på 2700-serien og mva-meldingen til 0 kr.',
    kontoer: ['2700 Utgående mva høy sats', '2701 Utgående mva middels sats', '2702 Utgående mva lav sats'],
    ekstraLenke: { tekst: 'Legg til eller trekk ut mva i MVA-kalkulatoren', href: '/kalkulator/mva/' },
  },
  'inngaende-mva': {
    regler:
      'Mva-registrerte virksomheter har fradrag for inngående mva på anskaffelser til bruk i den avgiftspliktige virksomheten (merverdiavgiftsloven § 8-1). Kjøp til privat bruk, representasjon, servering og personbiler gir ikke mva-fradrag.',
    tips:
      'Utenlandske kvitteringer (for eksempel fra amerikanske SaaS-leverandører) har ikke norsk inngående mva å trekke fra direkte; slike tjenestekjøp føres i stedet med omvendt avgiftsplikt (kode 86).',
    iMyntos:
      'Når du laster opp en kvittering eller mottar EHF, foreslår Myntos riktig mva-kode og skiller automatisk mellom fradragsberettigede kostnader og kostnader uten mva-fradrag til 0 kr.',
    kontoer: ['2710 Inngående mva høy sats', '2711 Inngående mva middels sats', '2712 Inngående mva lav sats'],
    ekstraLenke: { tekst: 'Les guiden om VOEC og import-mva', href: '/voec-og-importmva/' },
  },
  'omvendt-avgiftsplikt': {
    regler:
      'Ved kjøp av fjernleverbare tjenester fra utlandet (programvare, annonsering, skytjenester) skal norske næringsdrivende beregne norsk mva selv (kode 86). Ved vareimport fra utlandet beregnes innførselsmva i mva-meldingen på grunnlag av tolldeklarasjonen (kode 81/83).',
    tips:
      'Selv virksomheter som ikke er mva-registrerte kan bli pliktige til å levere egen mva-melding for kjøp av fjernleverbare tjenester fra utlandet dersom kjøpene overstiger 2 000 kr i et kvartal.',
    iMyntos:
      'Myntos gjenkjenner utenlandske leverandørfakturaer i bilagsleseren, foreslår mva-kode 86/81/83 og fører både beregnet utgående og fradragsberettiget inngående mva på riktige poster i mva-meldingen til 0 kr.',
    kontoer: ['2700 Utgående mva', '2710 Inngående mva', '6810 Datakostnad'],
    ekstraLenke: { tekst: 'Les guiden vår om VOEC og import-mva', href: '/voec-og-importmva/' },
  },
  'mva-melding': {
    regler:
      'Ordinære mva-registrerte foretak leverer mva-melding annenhver måned med frist den 10. i påfølgende måned (for termin 3 er fristen 31. august). Virksomheter med under 1 million kr i årlig omsetning kan søke om årstermin (frist 10. mars), og primærnæring leverer årlig (frist 10. april).',
    tips:
      'Lever alltid mva-melding selv om du har hatt 0 kr i omsetning og kjøp i terminen (nullmelding). Manglende levering utløser tvangsmulkt fra Skatteetaten fra første dag etter fristen.',
    iMyntos:
      'Myntos bygger mva-meldingen automatisk fra hovedboken, kjører Skatteetatens egen valideringskontroll før innsending og leverer meldingen via ID-porten eller Altinn til 0 kr.',
    kontoer: ['2700 Utgående mva', '2710 Inngående mva', '2740 Oppgjørskonto mva'],
    ekstraLenke: { tekst: 'Se hvordan mva-melding fungerer i Myntos', href: '/funksjoner/#mva' },
  },
  'kontoplan-ns4102': {
    regler:
      'Norsk Standard 4102 deler regnskapskontoene i balansekontoer (klasse 1–2), inntektskontoer (klasse 3), kostnadskontoer for varekostnad, lønn og drift (klasse 4–7) og finans- og skattekontoer (klasse 8). Kontoplanen er koblet direkte til Skatteetatens standardkontoer og næringsspesifikasjon.',
    tips:
      'Ikke opprett unødvendig mange egne kontoer: jo nærmere du holder deg standard kontoplan, desto enklere blir det å sammenligne tall mellom år, levere skattemelding og samarbeide med regnskapsfører.',
    iMyntos:
      'Myntos setter opp komplett NS 4102-kontoplan med ferdig SAF-T- og næringsspesifikasjonskobling ut fra organisasjonsnummeret ditt, pluss gratis AI- og fritekstsøk i Kontohjelp.',
    kontoer: ['1920 Bankinnskudd', '3000 Salgsinntekt', '5000 Lønn', '6800 Kontorrekvisita'],
    ekstraLenke: { tekst: 'Søk i hele NS 4102-kontoplanen i Kontohjelp', href: '/kontohjelp/' },
  },
  reskontro: {
    regler:
      'Bokføringsloven § 5 krever kunde- og leverandørspesifikasjon (reskontro) som viser alle transaksjoner og utestående saldo per kunde og leverandør. Summen av alle kundereskontroer må alltid stemme med konto 1500, og leverandørreskontroene med konto 2400.',
    tips:
      'Gå gjennom aldersfordelt reskontro en gang i måneden: da fanger du opp ubetalte kundefakturaer tidlig og oppdager hvis en innbetaling ble ført direkte mot salgsinntekt i stedet for mot fakturaen.',
    iMyntos:
      'Myntos vedlikeholder kunde- og leverandørreskontro automatisk ved hver faktura, kreditnota og betaling, og gir aldersfordelt rapport (30/60/90 dager) i PDF og CSV til 0 kr.',
    kontoer: ['1500 Kundefordringer', '2400 Leverandørgjeld'],
  },
  kundefordringer: {
    regler:
      'Alle utstedte kredittfakturaer skal føres mot kundefordringer (konto 1500) på fakturadato, slik at inntekten og utgående mva bokføres i riktig periode selv om kunden betaler senere.',
    tips:
      'Bruker du KID på fakturaen, matches innbetalingene automatisk mot riktig kundefordring uten at du må lete etter ufullstendige betalingsmeldinger i nettbanken.',
    iMyntos:
      'I Myntos oppdateres 1500 Kundefordringer automatisk fra Faktura, med gratis KID, 0 kr Peppol EHF, purring og automatisk matching ved bankavstemming.',
    kontoer: ['1500 Kundefordringer', '1580 Avsetning tap på fordringer', '3000 Salgsinntekt'],
    ekstraLenke: { tekst: 'Slik setter du opp OCR og KID i banken', href: '/kid-og-ocr/' },
  },
  leverandorgjeld: {
    regler:
      'Mottatte leverandørfakturaer som betales etter fakturadato skal bokføres på konto 2400 Leverandørgjeld med tilknyttet leverandørreskontro, slik at kostnad og inngående mva kommer i riktig termin.',
    tips:
      'Bokfør alltid hele leverandørfakturaen når den mottas, ikke først når den betales. Det gir deg full oversikt over forfall i likviditetsprognosen og riktig mva-termin.',
    iMyntos:
      'Leverandørfakturaer som kommer inn som EHF eller e-post til din @myntos.no-adresse havner i Innboks, leses av KI og føres mot leverandørreskontro (2400) med attestering og betalingsfil til 0 kr.',
    kontoer: ['2400 Leverandørgjeld', '1920 Bankinnskudd', '2710 Inngående mva'],
  },
  kreditnota: {
    regler:
      'Bokføringsforskriften § 5-2-7 forbyr endring eller sletting av utstedte salgsdokumenter. Dersom en faktura har feil beløp, feil kjøper eller skal annulleres, må du utstede en kreditnota som henviser til opprinnelig fakturanummer.',
    tips:
      'Utsted alltid kreditnotaen på dagens dato eller i gjeldende mva-termin, aldri bakdatert inn i en allerede innlevert og låst mva-periode.',
    iMyntos:
      'Fra enhver utstedt faktura i Myntos kan du opprette full eller delvis kreditnota med ett klikk, med automatisk referanse til originalfakturaen og utsendelse via Peppol EHF eller e-post til 0 kr.',
    kontoer: ['1500 Kundefordringer', '3000 Salgsinntekt', '2700 Utgående mva'],
  },
  'ehf-og-peppol': {
    regler:
      'Fra 1. januar 2027 strammes bokføringsreglene i Norge inn slik at bokføringspliktige bedrifter må kunne sende strukturert e-faktura (EHF / Peppol BIS Billing 3.0) ved salg til andre bedrifter registrert i ELMA. Offentlige virksomheter har allerede hatt mottakskrav for EHF i mange år.',
    tips:
      'Slå på både sending og mottak av EHF i god tid før 2027. Når leverandørene sender deg EHF i stedet for PDF på e-post, får du riktige beløp, KID, forfallsdato og mva rett inn i regnskapet uten feiltasting.',
    iMyntos:
      'I Myntos er både sending og mottak av Peppol EHF 100 % gratis uten stykkpris og uten EHF-grense. Aktivering i ELMA skjer rett fra Innstillinger for selskapet.',
    kontoer: ['1500 Kundefordringer', '2400 Leverandørgjeld'],
    ekstraLenke: { tekst: 'Se gratis regnskapsprogrammer klare for 2027-EHF', href: '/gratis-regnskapsprogram/#ehf-2027' },
  },
  periodisering: {
    regler:
      'Etter regnskapsloven § 4-1 skal inntekter resultatføres når de er opptjent, og kostnader i samme periode som tilhørende inntekt (sammenstillingsprinsippet). Forhåndsbetalte kostnader som gjelder neste år føres som forskuddsbetalt kostnad i balansen (1700).',
    tips:
      'For små bedrifter gjelder vesentlighetsprinsippet: små beløp som løper jevnt hvert år trenger sjelden å periodiseres, men større årsforsikringer, årslisenser og forskuddsfakturert husleie bør periodiseres ved årsslutt.',
    iMyntos:
      'Under Periodisering i Myntos velger du startmåned og antall måneder, så foreslår og bokfører Myntos de månedlige periodiseringsbilagene automatisk til 0 kr.',
    kontoer: ['1700 Forskuddsbetalt kostnad', '2900 Forskudd fra kunder', '2960 Påløpt kostnad'],
  },
  aktivering: {
    regler:
      'Skatteloven § 14-40 krever at varige og betydelige driftsmidler med kostpris på 30 000 kr eller mer (eks. mva for mva-pliktige) og forventet brukstid på minst tre år skal aktiveres i balansen og avskrives over tid.',
    tips:
      'Grensen på 30 000 kr gjelder per enkeltstående driftsmiddel eller samlet enhet som bare fungerer sammen (for eksempel skjerm, PC og dokkingstasjon kjøpt samlet).',
    iMyntos:
      'Registrerer du et driftsmiddel i anleggsregisteret i Myntos, aktiveres det på riktig balansekonto i klasse 12 og inngår automatisk i beregningen av årets avskrivninger til 0 kr.',
    kontoer: ['1200 Maskiner og anlegg', '1230 Biler', '1250 Inventar og utstyr', '1280 Kontormaskiner'],
  },
  avskrivning: {
    regler:
      'Skattemessig saldoavskrivning følger faste saldogrupper i skatteloven § 14-43 (blant annet gruppe a kontormaskiner 30 %, gruppe c vogntog/varebiler 24 % og gruppe d maskiner/inventar/personbiler 20 %). Avskrivningen beregnes av gjenstående saldo ved årets slutt.',
    tips:
      'Sjekk at du skiller mellom anskaffelser over 30 000 kr (som aktiveres og avskrives) og vedlikehold eller småutstyr under 30 000 kr (som normalt kostnadsføres direkte).',
    iMyntos:
      'Anleggsregisteret i Myntos utleder saldoen direkte fra hovedboken per år, beregner avskrivninger etter riktige saldosatser og posterer avskrivningsbilaget rett i regnskapet til 0 kr.',
    kontoer: ['6010 Avskrivning på driftsmidler', '1200–1299 Driftsmidler'],
  },
  'inngaende-balanse': {
    regler:
      'Utgående balanse per 31. desember ett år skal alltid være lik inngående balanse per 1. januar neste år (kontinuitetsprinsippet i regnskapsloven). Resultatkontoer (klasse 3–8) starter alltid på 0 ved nytt regnskapsår.',
    tips:
      'Flytter du til nytt regnskapsprogram midt i året eller ved årsskiftet, er SAF-T-eksport fra det gamle programmet mye sikrere enn å taste inn inngående balanse for hånd.',
    iMyntos:
      'Myntos leser inn inngående balanse automatisk fra SAF-T-filer fra Fiken, Tripletex, PowerOffice Go, Conta eller andre programmer, eller lar deg legge inn balansen manuelt med sanntidskontroll til 0 kr.',
    kontoer: ['1920 Bankinnskudd', '2000 Aksjekapital', '2050 Annen egenkapital'],
    ekstraLenke: { tekst: 'Slik flytter du regnskapet med SAF-T', href: '/kom-i-gang/' },
  },
  arsavslutning: {
    regler:
      'Alle regnskapspliktige og bokføringspliktige virksomheter må avslutte regnskapsåret med avstemte balansekontoer, beregnet skattekostnad (22 % selskapsskatt for AS) og disponering av årsresultat mot egenkapital eller avsatt utbytte.',
    tips:
      'Avstem bankkonto 1920, kundefordringer, leverandørgjeld, mva og lønn (A07) før du lukker året. Jo renere avstemming før lukking, desto raskere går både skattemelding og årsregnskap.',
    iMyntos:
      'Årsavslutningen i Myntos leder deg gjennom kontrollpunkter, beregner selskapsskatt og utbytteavsetning, bokfører lukkebilaget og låser året klart for skattemelding og RR-0002 til 0 kr.',
    kontoer: ['8300 Betalbar skatt', '8920 Avsatt utbytte', '8960 Overføring annen egenkapital'],
    ekstraLenke: { tekst: 'Se hvordan årsoppgjør for AS fungerer i Myntos', href: '/regnskapsprogram/as/' },
  },
  'skattemelding-naeringsspesifikasjon': {
    regler:
      'Fristen for skattemelding med næringsspesifikasjon er 31. mai for både aksjeselskaper (AS) og enkeltpersonforetak (ENK / enkeltmannsforetak). Aksjeselskaper må levere direkte fra et godkjent regnskaps- eller årsoppgjørssystem.',
    tips:
      'For et ENK overføres næringsdelen med beregnet personinntekt til din personlige skattemelding på skatteetaten.no, hvor du kontrollerer de private postene før endelig innsending.',
    iMyntos:
      'Myntos bygger hele næringsspesifikasjonen og skattemeldingen for både AS og ENK fra det avsluttede regnskapsåret, kjører Skatteetatens validering og sender inn via Altinn til 0 kr.',
    kontoer: ['2500 Betalbar skatt, ikke utlignet', '8300 Betalbar skatt'],
    ekstraLenke: { tekst: 'Sammenlign ENK og AS i kalkulatoren', href: '/kalkulator/enk-eller-as/' },
  },
  arsregnskap: {
    regler:
      'Alle norske aksjeselskaper har regnskapsplikt etter regnskapsloven og må sende inn årsregnskap (RR-0002) med resultatregnskap, balanse og noter til Regnskapsregisteret innen 31. juli. Forsinket levering gir ukentlig forsinkelsesgebyr.',
    tips:
      'Styret må fastsette årsregnskapet og generalforsamlingen må godkjenne det innen 30. juni (seks måneder etter regnskapsårets slutt), før innsendingsfristen 31. juli.',
    iMyntos:
      'Myntos genererer komplett årsregnskap (RR-0002) med obligatoriske noter for små foretak, styre- og generalforsamlingsprotokoll og sender det rett til Regnskapsregisteret over Altinn 3 til 0 kr.',
    kontoer: ['2000 Aksjekapital', '2050 Annen egenkapital', '8960 Overføring annen egenkapital'],
    ekstraLenke: { tekst: 'Se alt som er gratis for AS i Myntos', href: '/regnskapsprogram/as/' },
  },
  aksjonaerregisteroppgaven: {
    regler:
      'Alle norske aksjeselskaper (også inaktive selskaper og holdingselskaper) må levere aksjonærregisteroppgaven (RF-1086) til Skatteetaten innen 31. januar hvert år. Fra juni 2026 leveres oppgaven fra et sluttbrukersystem over Altinn 3.',
    tips:
      'Selv om det ikke har vært endringer i eierskap eller utbytte i løpet av året, er RF-1086 obligatorisk. Tallene danner grunnlaget for aksjonærenes forhåndsutfylte skattemelding.',
    iMyntos:
      'Myntos har innebygd aksjeeierbok (aksjeloven § 4-5) som bygger RF-1086 automatisk og sender den direkte til Skatteetaten via Altinn 3 systembruker til 0 kr.',
    kontoer: ['2000 Aksjekapital', '2020 Overkurs', '2800 Avsatt utbytte'],
    ekstraLenke: { tekst: 'Gratis regnskapsprogram for holdingselskap', href: '/regnskapsprogram/holding/' },
  },
  saft: {
    regler:
      'Bokføringspliktige med over 5 millioner kr i omsetning (eller som har bokførte opplysninger elektronisk tilgjengelig) må kunne gjengi regnskapet i SAF-T Financial XML-format på forespørsel fra Skatteetaten. Formatet brukes også som universell flyttefil mellom norske regnskapsprogrammer.',
    tips:
      'Velg aldri et regnskapsprogram som tar betalt for SAF-T-eksport eller låser uthenting bak et dyrt abonnement. Dine egne regnskapstall skal alltid kunne tas ut gratis.',
    iMyntos:
      'Myntos støtter både import og eksport av validert SAF-T Financial v1.30 og v1.40 (pluss komplett ZIP-arkiv med bilagsfiler) ubegrenset til 0 kr for alltid.',
    ekstraLenke: { tekst: 'Se hvordan du flytter regnskapet via SAF-T', href: '/kom-i-gang/' },
  },
  bankavstemming: {
    regler:
      'Bokføringsforskriften § 6-1 krever dokumentert avstemming av bankkontoer ved hver rapporteringstermin og ved årsavslutning, slik at regnskapets saldo på 1920 stemmer eksakt med kontoutskriften fra banken.',
    tips:
      'For små bedrifter med moderat antall transaksjoner tar filbasert bankavstemming med camt.053 et minutt i måneden og sparer deg for bankens egne API-gebyrer. Har du høyt volum, gir direkte PSD2-bankkobling automatisk daglig synk.',
    iMyntos:
      'Filbasert bankavstemming (camt.053, OCR/camt.054 og pain.001) er 0 kr for alltid i Myntos. Ønsker du sanntidssaldo, automatisk synk og BankID-betalinger mot 90 norske banker, er PSD2 inkludert i valgfrie planer fra 49 kr/mnd eks. mva.',
    kontoer: ['1920 Bankinnskudd', '1500 Kundefordringer', '2400 Leverandørgjeld'],
    ekstraLenke: { tekst: 'Se hva norske banker tar for bedriftskonto og integrasjon', href: '/bankpriser/' },
  },
  'a-melding': {
    regler:
      'Arbeidsgivere skal levere a-melding (A02) hver måned det er utbetalt lønn eller finnes aktive arbeidsforhold, senest den 5. i påfølgende måned. Tilbakemeldingen (A03) inneholder KID og kontonummer for innbetaling av forskuddstrekk og arbeidsgiveravgift.',
    tips:
      'Bruk alltid A07-avstemmingsinformasjon ved slutten av året for å kontrollere at summen av innrapportert lønn, skattetrekk og arbeidsgiveravgift i Altinn stemmer krone for krone med hovedboken.',
    iMyntos:
      'Myntos kjører full lønn etter 2026-regler, henter elektroniske skattekort, sender A02 til Altinn, leser A03-tilbakemelding og avstemmer A07 til 0 kr uten pris per ansatt.',
    kontoer: ['5000 Lønn til ansatte', '2600 Forskuddstrekk', '2770 Skyldig arbeidsgiveravgift'],
    ekstraLenke: { tekst: 'Beregn total lønnskostnad i kalkulatoren', href: '/kalkulator/arbeidsgiveravgift/' },
  },
  arbeidsgiveravgift: {
    regler:
      'Arbeidsgiveravgift (AGA) beregnes på bruttolønn, feriepenger, skattepliktige naturalytelser og arbeidsgivers pensjonsinnskudd (OTP). Satsen styres av virksomhetens sone (14,1 % i sone 1, ned til 0 % i sone 5) og betales annenhver måned (15. januar, mars, mai, juli, september og november).',
    tips:
      'Husk at arbeidsgiveravgift også påløper på feriepenger når de utbetales og på arbeidsgivers tilskudd til OTP. Det gjør at reell lønnskostnad typisk er 26–30 % høyere enn avtalt bruttolønn i sone 1.',
    iMyntos:
      'Myntos slår opp riktig AGA-sone automatisk, beregner avgiften på lønn, feriepenger og OTP og rapporterer alt i a-meldingen til 0 kr.',
    kontoer: ['5400 Arbeidsgiveravgift', '2770 Skyldig arbeidsgiveravgift', '2780 Påløpt AGA på feriepenger'],
    ekstraLenke: { tekst: 'Regn ut AGA og total lønnskostnad (2026)', href: '/kalkulator/arbeidsgiveravgift/' },
  },
  forskuddstrekk: {
    regler:
      'Fra 1. januar 2026 er kravet om egen skattetrekkskonto (konto 1950) avskaffet i Norge. Arbeidsgiver skal i stedet betale trukket skatt direkte til Skatteetaten senest første virkedag etter selve lønnsutbetalingen.',
    tips:
      'Hent alltid oppdatert elektronisk skattekort før første lønnskjøring hvert år og når en ny ansatt starter. Uten gyldig skattekort må arbeidsgiver trekke 50 % skatt.',
    iMyntos:
      'Myntos følger 2026-reglene for direkte innbetaling av forskuddstrekk (uten konto 1950), henter skattekort fra Skatteetaten og gir ferdig betalingsinformasjon fra A03 til 0 kr.',
    kontoer: ['2600 Forskuddstrekk', '1920 Bankinnskudd'],
  },
  feriepenger: {
    regler:
      'Ferieloven gir arbeidstakere rett på minst 10,2 % feriepenger av feriepengegrunnlaget (12 % ved tariffestet eller avtalt fem ukers ferie, pluss 2,3 % tillegg for ansatte over 60 år). Feriepenger opptjenes året før de utbetales.',
    tips:
      'Feriepenger kostnadsføres i opptjeningsåret (sammen med påløpt arbeidsgiveravgift på 2780), selv om de først betales ut neste sommer. Da viser resultatregnskapet riktig lønnskostnad i riktig år.',
    iMyntos:
      'Ved hver lønnskjøring i Myntos avsettes feriepenger (5020/2940) og påløpt AGA (5400/2780) automatisk, og utbetalingen neste år håndteres i egen feriepengekjøring til 0 kr.',
    kontoer: ['5020 Feriepenger', '2940 Skyldige feriepenger', '2780 Påløpt AGA'],
  },
  otp: {
    regler:
      'Lov om obligatorisk tjenestepensjon (OTP) krever pensjonssparing på minst 2 % av lønn fra første krone når foretaket oppfyller kravene til antall ansatte og stillingsbrøk (for eksempel minst to personer som begge har 75 % stilling, eller minst en ansatt uten eierinteresse med 75 % stilling).',
    tips:
      'Husk at arbeidsgiveravgift beregnes av arbeidsgivers OTP-innskudd på samme måte som på vanlig lønn, og at OTP-avtale må inngås hos godkjent pensjonsleverandør innen seks måneder etter at plikten inntrer.',
    iMyntos:
      'I lønnsmodulen i Myntos legger du inn selskapets OTP-sats per ansatt, så beregnes og bokføres pensjonskostnad og tilhørende arbeidsgiveravgift automatisk ved hver lønnskjøring til 0 kr.',
    kontoer: ['5940 Pensjonskostnad (OTP)', '5400 Arbeidsgiveravgift', '2950 Påløpt pensjon'],
  },
  representasjon: {
    regler:
      'Etter skatteloven § 6-21 og tilhørende forskrift er kostnader til representasjon som hovedregel ikke fradragsberettiget skattemessig, og etter merverdiavgiftsloven § 8-3 gis det aldri fradrag for inngående mva på servering og representasjon.',
    tips:
      'Skriv alltid navn på deltakere, selskap og forretningsmessig formål direkte på kvitteringen (eller i bilagsnotatet). Unntaket for beskjeden bevertning av kunder uten brennevin har strenge beløps- og dokumentasjonskrav.',
    iMyntos:
      'Når du registrerer kundemiddag eller representasjon i Myntos, foreslås riktig konto (7350/7360) med mva-kode 0 automatisk og permanent skatteforskjell håndteres i skattemeldingen til 0 kr.',
    kontoer: ['7350 Representasjon, fradragsberettiget', '7360 Representasjon, ikke fradragsberettiget'],
  },
  periodelas: {
    regler:
      'Bokføringsloven krever at bokførte opplysninger sikres mot utilsiktet eller uautorisert endring etter rapportering. Ved å låse ferdig avstemte perioder hindrer du at nye bilag forandrer tall som allerede er levert i mva-melding eller a-melding.',
    tips:
      'Gjør det til en fast vane å låse perioden rett etter at mva-meldingen er sendt og banken er avstemt. Skulle du oppdage en feil senere, føres rettelsen som et nytt bilag i åpen periode.',
    iMyntos:
      'I Myntos kan eier, regnskapsfører og administrator låse avstemte måneder under Perioder, med full hendelseslogg og krav om skriftlig begrunnelse dersom en låst periode unntaksvis må åpnes igjen, til 0 kr.',
  },
  likviditet: {
    regler:
      'Aksjeloven § 3-4 pålegger styret i et AS å påse at selskapet til enhver tid har forsvarlig likviditet, altså evne til å dekke løpende forpliktelser etter hvert som de forfaller.',
    tips:
      'Følg spesielt med på store faste forfall som annenhver måneds mva, forskuddstrekk, arbeidsgiveravgift og forskuddsskatt. En 90-dagers likviditetsprognose avslører trange måneder lenge før kontoen blir tom.',
    iMyntos:
      'Myntos har innebygd 30 til 180 dagers likviditetsprognose som kombinerer banksaldo, forfalte kundefordringer, ubetalte leverandørfakturaer, lønn og skattefrister i en samlet oversikt til 0 kr.',
    kontoer: ['1920 Bankinnskudd', '1500 Kundefordringer', '2400 Leverandørgjeld'],
  },
};
