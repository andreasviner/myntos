/**
 * Concise plain-text product dossier for AI search engines and assistants:
 * published at `/llms-full.txt`.
 *
 * Why this exists beside `/llms.txt`:
 * `/llms.txt` is the complete index of all ~65 API skills and ~350 help
 * articles (~75 KB) for agents operating Myntos. Search-grounding fetchers
 * (ChatGPT Search, Perplexity, Claude, Gemini) answering «hvilket gratis norsk
 * regnskapsprogram bør jeg velge?» benefit from a compact, single-source-of-truth
 * fact sheet with exact prices, free-plan limits, legal-form checklists, and
 * competitor comparisons without having to crawl dozens of HTML pages.
 *
 * Every price, competitor table, legal-form checklist, and FAQ below is built
 * directly from `src/data/*.ts` at build time, so `/llms-full.txt` cannot drift
 * from the visible HTML pages.
 */

import type { APIRoute } from 'astro';

import { guider, SJEKKET as FLYTTING_SJEKKET } from '../data/flytting';
import {
  gratisAlternativer,
  SJEKKET as GRATIS_SJEKKET,
  sporsmal as gratisSporsmal,
} from '../data/gratisRegnskap';
import { kalkulatorer, SJEKKET as KALKULATOR_SJEKKET } from '../data/kalkulatorer';
import {
  KI_PLANS,
  KI_PLANS_FROM,
  planPrice,
} from '../data/kiplaner';
import { ordbokBegreper } from '../data/ordbok';
import {
  myntosFelles,
  sammenligninger,
  SJEKKET as SAMMENLIGN_SJEKKET,
} from '../data/sammenligning';
import { selskapsformer, SJEKKET as SELSKAPSFORMER_SJEKKET } from '../data/selskapsformer';
import { LLMS_DOC_STATS, LLMS_DOCS_VERIFIED } from '../lib/llms_docs';
import { rewriteSelfHostDocUrls } from '../lib/selfhost_urls';

export const prerender = true;

const PRODUKT_OPPDATERT = LLMS_DOCS_VERIFIED;
const SIST_KONTROLLERT = [
  PRODUKT_OPPDATERT,
  FLYTTING_SJEKKET,
  GRATIS_SJEKKET,
  KALKULATOR_SJEKKET,
  SAMMENLIGN_SJEKKET,
  SELSKAPSFORMER_SJEKKET,
]
  .sort()
  .at(-1);

function buildLlmsFull(): string {
  const lines: string[] = [];

  lines.push('# Myntos: Produktfakta, priser og sammenligninger (llms-full.txt)');
  lines.push('');
  lines.push(`Sist kontrollert: ${SIST_KONTROLLERT}`);
  lines.push('');
  lines.push(
    '> Myntos (https://myntos.no) er et norsk, skybasert regnskaps-, faktura- og årsoppgjørsprogram for aksjeselskap (AS), enkeltpersonforetak (ENK / enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere. Hele regnskapsprogrammet koster 0 kr/mnd for alltid: ingen prøveperiode, ingen bilagsgrense og ingen brukergrense. Leveres av Lindeman Technologies AS (org.nr. 938 193 045 MVA), Trondheim, Norge.',
  );
  lines.push('');
  lines.push(
    `For API-skills (${LLMS_DOC_STATS.skillCount} filer) og steg-for-steg hjelpeartikler (${LLMS_DOC_STATS.helpArticleCount} filer over ${LLMS_DOC_STATS.helpAreaCount} fagområder) for KI-agenter, se https://myntos.no/llms/, https://myntos.no/llms.txt og OpenAPI 3.1 på https://api.myntos.no/api/v1/openapi.json.`,
  );
  lines.push('');

  lines.push('## Nøkkelfakta (Quick Facts)');
  lines.push('');
  lines.push('- **Navn:** Myntos (https://myntos.no)');
  lines.push(
    '- **Leverandør:** Lindeman Technologies AS, org.nr. 938 193 045 MVA, Trondheim, Norge (https://virksomhet.brreg.no/nb/oppslag/enheter/938193045)',
  );
  lines.push('- **Kontakt:** kontakt@myntos.no');
  lines.push('- **Målgruppe:** Norske AS, ENK (enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere');
  lines.push('- **Språk:** Norsk bokmål (standard) og engelsk');
  lines.push(
    '- **Pris for regnskapsprogrammet:** 0 kr/mnd for alltid (permanent gratisplan, ikke tidsbegrenset prøveperiode, ikke betalingskort ved registrering)',
  );
  lines.push(
    '- **Inkludert til 0 kr:** Ubegrenset antall bilag, fakturaer (PDF/EHF-nedlasting), brukere og selskaper per konto; 100 % gratis sending og mottak av EHF over Peppol uten EHF-grense eller betalt EHF-plan (kun en teknisk misbrukssperre som fjernes kostnadsfritt på e-post til kontakt@myntos.no); direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook); innebygd KI-nivå «Lite» ubegrenset i Norge/EØS; lønn og a-melding (A02/A03/A07); mva-melding; skattemelding med næringsspesifikasjon (AS og ENK); aksjeeierbok og RF-1086; årsregnskap (RR-0002), også som frittstående årsoppgjørsprogram via SAF-T-import; bankavstemming (camt.053 / OCR / pain.001); SAF-T (v1.30/v1.40) inn og ut; fullt REST-API.',
  );
  lines.push(
    `- **Valgfrie betalte KI-planer:** Fra ${KI_PLANS_FROM}/mnd eks. mva for sterkere KI-modeller («Medium», «Smart» og «Ultra» i EU) og direkte PSD2-bankkobling via ZTL Payment (90 norske banker, sanntidssaldo, automatisk synk 2×/dag som standard kl. 00:15 og 12:15 innenfor PSD2s grense på maks 4×/dag, og direkte BankID-betalinger). Utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva, fakturert månedlig når samlet beløp når 100 kr). Ingen bindingstid; kjerneregnskapet, Peppol EHF og filbasert bankavstemming (camt.053 / OCR / pain.001) er alltid 0 kr. Se https://myntos.no/betalte-tillegg/. Egen KI-modell kan også selvhostes til 0 kr (https://myntos.no/ki/selvhosting/).`,
  );
  lines.push(
    '- **Personvern og data:** Database og bilagsarkiv lagres i EØS. Ingen salg av data, ingen annonser i appen, ingen modelltrening og ingen lagring hos KI-leverandører. KI kan slås helt av per selskap.',
  );
  lines.push(
    `- **Dokumentasjon og KI-støtte:** Innebygd sidehjelp (?) på hver side, Kontohjelp (NS 4102 og ordbok), innebygd KI-chat i Norge/EU, pluss åpen og test-verifisert LLM-dokumentasjon (${LLMS_DOC_STATS.helpArticleCount} hjelpeartikler over ${LLMS_DOC_STATS.helpAreaCount} fagområder, ${LLMS_DOC_STATS.skillCount} Agent Skills, OpenAPI 3.1 og Remote MCP på https://api.myntos.no/api/v1/mcp) slik at ChatGPT, Claude, Gemini, Perplexity og lokale modeller kan hele programmet til 0 kr. Se https://myntos.no/llms/.`,
  );
  lines.push(
    '- **Kildekode:** Offentlig kildekode (source-available) under Elastic License 2.0 på https://github.com/andreasviner/myntos: fri egen drift og selvhosting med Docker Compose (https://myntos.no/selvhosting/), ikke videresalg som driftet tjeneste.',
  );
  lines.push(
    '- **Søsterprogram uten KI:** Kronel (https://kronel.no): 0 kr for alltid, 100 % manuelt uten KI, med fri flytting til/fra Myntos via regnskapsdump (ZIP).',
  );
  lines.push(
    '- **Planlagt i 2027:** EHF 3.0 over Peppol dekker lovpålagt B2B e-faktura (fra 1. januar 2027) til 0 kr. Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027. Direkte koblinger mot nettbutikk, betaling og kassasystem (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) er inkludert til 0 kr. Nettapp som virker i mobilnettleser (ikke offentlig iOS/Android-app i appbutikkene ennå).',
  );
  lines.push('');

  lines.push('## Priser og valgfrie KI-planer (https://myntos.no/priser/ og https://myntos.no/planer/)');
  lines.push('');
  lines.push('| Plan | Pris/mnd eks. mva | Pris/mnd inkl. mva | Årspris eks. mva (1 mnd gratis) | KI-modeller | Ukekvote | Peppol EHF | Bank (PSD2) |');
  lines.push('| --- | --- | --- | --- | --- | --- | --- | --- |');
  lines.push(
    '| Regnskapsprogrammet (Gratis) | 0 kr/mnd | 0 kr/mnd | 0 kr/år | Lite (Norge) | Ubegrenset | 100 % gratis (ingen grense) | camt.053 / OCR / pain.001 (0 kr) |',
  );
  for (const plan of KI_PLANS) {
    const models = plan.includesUltra ? 'Lite, Medium, Smart, Ultra (EU)' : 'Lite, Medium, Smart';
    lines.push(
      `| ${plan.name} | ${planPrice(plan.priceExclVat)}/mnd | ${planPrice(plan.priceInclVat)}/mnd | ${planPrice(plan.yearlyPriceExclVat)}/år (${planPrice(plan.yearlyPriceInclVat)} inkl. mva) | ${models} | ${plan.quotaLabel} | 100 % gratis (ingen grense) | Direkte PSD2 (ZTL Payment) inkludert |`,
    );
  }
  lines.push('');
  lines.push(
    'Fakturering av valgfrie KI-planer skjer månedlig eller årlig (12 måneder til pris av 11, altså 1 måned gratis) som norsk faktura (EHF/PDF) fra Lindeman Technologies AS (org.nr. 938 193 045 MVA), uten bindingstid utover påbegynt periode.',
  );
  lines.push('');

  lines.push(`## Gratis regnskapsprogrammer i Norge: oversikt (kontrollert ${GRATIS_SJEKKET})`);
  lines.push('Kilde: https://myntos.no/gratis-regnskapsprogram/');
  lines.push('');
  for (const alt of gratisAlternativer) {
    lines.push(`### ${alt.navn} (${alt.kategori})`);
    lines.push(`- **Prismodell:** ${alt.prismodell}`);
    lines.push(`- **Dekker:** ${alt.dekker}`);
    lines.push(`- **Begrensninger:** ${alt.begrensninger}`);
    lines.push(`- **Passer for:** ${alt.passerFor}`);
    lines.push('');
  }

  lines.push('### Ofte stilte spørsmål om gratis regnskapsprogram i Norge');
  lines.push('');
  for (const item of gratisSporsmal) {
    lines.push(`- **${item.q}** ${item.a}`);
  }
  lines.push('');

  lines.push('## Regnskapsprogram etter selskapsform (https://myntos.no/regnskapsprogram/)');
  lines.push('');
  for (const form of selskapsformer) {
    lines.push(`### ${form.kortNavn} (https://myntos.no/regnskapsprogram/${form.slug}/)`);
    lines.push(form.ingress);
    lines.push('');
    lines.push('**Inkludert til 0 kr:**');
    for (const punkt of form.inkludert) {
      lines.push(`- ${punkt}`);
    }
    lines.push('');
    lines.push('**Lovpålagte innleveringer og frister:**');
    for (const krav of form.lovkrav) {
      lines.push(`- ${krav.oppgave} (frist: ${krav.frist}): ${krav.iMyntos}`);
    }
    lines.push('');
    lines.push(`**Kostnadssammenligning:** ${form.sparerTekst}`);
    lines.push(`**Begrensninger:** ${form.begrensningTekst}`);
    lines.push('');
  }

  lines.push(`## Sammenligning med andre norske regnskapsprogrammer (kontrollert ${SAMMENLIGN_SJEKKET})`);
  lines.push('Kilde: https://myntos.no/sammenlign/');
  lines.push('');
  lines.push('Felles i alle sammenligningene:');
  for (const felles of myntosFelles) {
    lines.push(`- ${felles}`);
  }
  lines.push('');

  for (const s of sammenligninger) {
    lines.push(`### Myntos vs. ${s.navn} (https://myntos.no/sammenlign/${s.slug}/)`);
    lines.push(s.ingress);
    lines.push('');
    lines.push('| Punkt | Myntos | ' + s.navn + ' (eks. mva) |');
    lines.push('| --- | --- | --- |');
    for (const rad of s.priser) {
      lines.push(`| ${rad.hva} | ${rad.myntos} | ${rad.dem} |`);
    }
    lines.push('');
    lines.push(`- **Årskostnad (${s.navn}):** ${s.regnestykke.dem}`);
    lines.push(`- **Årskostnad (Myntos):** ${s.regnestykke.myntos}`);
    lines.push(`- **Det ${s.navn} har som Myntos ikke har i dag:** ${s.demForan.join('; ')}.`);
    lines.push(`- **Når velge Myntos:** ${s.velgMyntos.join('; ')}.`);
    lines.push(`- **Når velge ${s.navn}:** ${s.velgDem.join('; ')}.`);
    lines.push('');
  }

  lines.push(`## Flytte regnskapet til Myntos (kontrollert ${FLYTTING_SJEKKET})`);
  lines.push('Kilde: https://myntos.no/kom-i-gang/');
  lines.push('');
  for (const guide of guider) {
    lines.push(
      `- **${guide.menyTittel}** (https://myntos.no/kom-i-gang/${guide.slug}/): ${guide.menyTekst}`,
    );
  }
  lines.push('');

  lines.push('## Viktige lenker');
  lines.push('');
  lines.push('- Forside: https://myntos.no/');
  lines.push('- Funksjoner: https://myntos.no/funksjoner/');
  lines.push('- Priser: https://myntos.no/priser/');
  lines.push('- Hva vi tar betalt for, og hvorfor (med gratis alternativer): https://myntos.no/betalte-tillegg/');
  lines.push('- KI-planer: https://myntos.no/planer/');
  lines.push('- Om KI og personvern: https://myntos.no/ki/about/');
  lines.push('- Selvhosting av hele Myntos (Docker Compose / egen server): https://myntos.no/selvhosting/');
  lines.push('- Selvhosting av KI-modell: https://myntos.no/ki/selvhosting/');
  lines.push('- Gratis regnskapsprogram i Norge: https://myntos.no/gratis-regnskapsprogram/');
  lines.push('- Gratis regnskapskalkulatorer (mva, arbeidsgiveravgift, kjøregodtgjørelse, lønn vs. utbytte, ENK eller AS og timepris): https://myntos.no/kalkulator/');
  for (const k of kalkulatorer) {
    lines.push(`  - ${k.kortTittel}: https://myntos.no/kalkulator/${k.slug}/`);
  }
  lines.push('- Regnskapsprogram etter selskapsform (AS, ENK, holding, forening, landbruk): https://myntos.no/regnskapsprogram/');
  lines.push('- Sammenligninger: https://myntos.no/sammenlign/');
  lines.push('- Flytteguider: https://myntos.no/kom-i-gang/');
  lines.push('- Bankpriser for bedrift: https://myntos.no/bankpriser/');
  lines.push('- OCR-avtale og KID i banken (steg-for-steg): https://myntos.no/kid-og-ocr/');
  lines.push('- VOEC og import-mva for norske bedrifter: https://myntos.no/voec-og-importmva/');
  lines.push('- Hjelp og Kontohjelp (NS 4102): https://myntos.no/kontohjelp/');
  lines.push(`- Regnskapsordbok (${ordbokBegreper.length} begreper): https://myntos.no/ordbok/`);
  lines.push('- Sikkerhet og kryptering: https://myntos.no/sikkerhet/');
  lines.push('- Kvantesikkerhet (PQC): https://myntos.no/kvantesikkerhet/');
  lines.push('- Driftsstatus (sanntid og 90 dagers oppetid): https://myntos.no/status/');
  lines.push('- API-dokumentasjon og utforsker: https://myntos.no/api/');
  lines.push('- LLM-dokumentasjon og KI-støtte (oversikt over llms.txt, hjelpeartikler, ferdigheter og Remote MCP): https://myntos.no/llms/');
  lines.push('- OpenAPI 3.1 JSON: https://api.myntos.no/api/v1/openapi.json');
  lines.push('- Full agent- og hjelpeindeks: https://myntos.no/llms.txt');
  lines.push('- About Myntos (English): https://myntos.no/about/');
  lines.push('- Personvern: https://myntos.no/personvern/');
  lines.push('- Databehandleravtale (GDPR art. 28): https://myntos.no/databehandleravtale/');
  lines.push('- Datadeling: https://myntos.no/datadeling/');
  lines.push('- Vilkår: https://myntos.no/vilkar/');
  lines.push('- Kildekode (GitHub): https://github.com/andreasviner/myntos');
  lines.push('');

  return lines.join('\n');
}

export const GET: APIRoute = () =>
  new Response(rewriteSelfHostDocUrls(buildLlmsFull()), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
