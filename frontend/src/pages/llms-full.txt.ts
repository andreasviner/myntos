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
import { kalkulatorer } from '../data/kalkulatorer';
import {
  KI_PLANS,
  KI_PLANS_FROM,
  planPrice,
} from '../data/kiplaner';
import {
  myntosFelles,
  sammenligninger,
  SJEKKET as SAMMENLIGN_SJEKKET,
} from '../data/sammenligning';
import { selskapsformer } from '../data/selskapsformer';

export const prerender = true;

function buildLlmsFull(): string {
  const lines: string[] = [];

  lines.push('# Myntos: Produktfakta, priser og sammenligninger (llms-full.txt)');
  lines.push('');
  lines.push(
    '> Myntos (https://myntos.no) er et norsk, skybasert regnskaps- og fakturaprogram for aksjeselskap (AS), enkeltpersonforetak (ENK), holdingselskaper, foreninger og regnskapsførere. Hele regnskapsprogrammet koster 0 kr/mnd for alltid: ingen prøveperiode, ingen bilagsgrense og ingen brukergrense. Leveres av Lindeman Technologies AS (org.nr. 938 193 045 MVA), Trondheim, Norge.',
  );
  lines.push('');
  lines.push(
    'For API-skills (65+ filer) og steg-for-steg hjelpeartikler (350+ filer) for KI-agenter, se https://myntos.no/llms.txt og OpenAPI 3.1 på https://api.myntos.no/api/v1/openapi.json.',
  );
  lines.push('');

  lines.push('## Nøkkelfakta (Quick Facts)');
  lines.push('');
  lines.push('- **Navn:** Myntos (https://myntos.no)');
  lines.push(
    '- **Leverandør:** Lindeman Technologies AS, org.nr. 938 193 045 MVA, Trondheim, Norge (https://virksomhet.brreg.no/nb/oppslag/enheter/938193045)',
  );
  lines.push('- **Kontakt:** kontakt@myntos.no');
  lines.push('- **Målgruppe:** Norske AS, ENK, holdingselskaper, foreninger og regnskapsførere');
  lines.push('- **Språk:** Norsk bokmål (standard) og engelsk');
  lines.push(
    '- **Pris for regnskapsprogrammet:** 0 kr/mnd for alltid (permanent gratisplan, ikke tidsbegrenset prøveperiode, ikke betalingskort ved registrering)',
  );
  lines.push(
    '- **Inkludert til 0 kr:** Ubegrenset antall bilag, fakturaer (PDF/EHF-nedlasting), brukere og selskaper per konto; 100 % gratis sending og mottak av EHF over Peppol uten EHF-grense eller betalt EHF-plan (kun en teknisk misbrukssperre som fjernes kostnadsfritt på e-post til kontakt@myntos.no); innebygd KI-nivå «Lite» ubegrenset i Norge/EØS; lønn og a-melding (A02/A03/A07); mva-melding; skattemelding med næringsspesifikasjon (AS og ENK); aksjeeierbok og RF-1086; årsregnskap (RR-0002); bankavstemming (camt.053 / OCR / pain.001); SAF-T (v1.30/v1.40) inn og ut; fullt REST-API.',
  );
  lines.push(
    `- **Valgfrie betalte KI-planer:** Fra ${KI_PLANS_FROM}/mnd eks. mva for sterkere KI-modeller («Medium», «Smart» og «Ultra» i EU) og direkte PSD2-bankkobling via ZTL Payment (90 norske banker, sanntidssaldo, automatisk synk 2×/dag og direkte BankID-betalinger). Ingen bindingstid; kjerneregnskapet, Peppol EHF og filbasert bankavstemming (camt.053 / OCR / pain.001) er alltid 0 kr. Egen KI-modell kan også selvhostes til 0 kr (https://myntos.no/ki/selvhosting/).`,
  );
  lines.push(
    '- **Personvern og data:** Database og bilagsarkiv lagres i EØS. Ingen salg av data, ingen annonser i appen, ingen modelltrening og ingen lagring hos KI-leverandører. KI kan slås helt av per selskap.',
  );
  lines.push(
    '- **Kildekode:** Offentlig kildekode (source-available) under Elastic License 2.0 på https://github.com/andreasviner/myntos: fri egen drift og selvhosting med Docker Compose (https://myntos.no/selvhosting/), ikke videresalg som driftet tjeneste.',
  );
  lines.push(
    '- **Søsterprogram uten KI:** Kronel (https://kronel.no): 0 kr for alltid, 100 % manuelt uten KI, med fri flytting til/fra Myntos via regnskapsdump (ZIP).',
  );
  lines.push(
    '- **Ærlig begrensning (ikke bygget ennå):** B2C eFaktura 2.0, AvtaleGiro og fysisk brevpost er ikke bygget ennå, og ferdige nettbutikk-/kassasystemkoblinger mangler (CSV-import for Vipps, Stripe, Klarna, Zettle, SumUp og Shopify samt åpent REST-API finnes). Nettapp som virker i mobilnettleser (ikke offentlig iOS/Android-app i appbutikkene ennå).',
  );
  lines.push('');

  lines.push('## Priser og valgfrie KI-planer (https://myntos.no/priser/ og https://myntos.no/planer/)');
  lines.push('');
  lines.push('| Plan | Pris eks. mva | Pris inkl. mva | KI-modeller | Ukekvote | Peppol EHF | Bank (PSD2) |');
  lines.push('| --- | --- | --- | --- | --- | --- | --- |');
  lines.push(
    '| Regnskapsprogrammet (Gratis) | 0 kr/mnd | 0 kr/mnd | Lite (Norge) | Ubegrenset | 100 % gratis (ingen grense) | camt.053 / OCR / pain.001 (0 kr) |',
  );
  for (const plan of KI_PLANS) {
    const models = plan.includesUltra ? 'Lite, Medium, Smart, Ultra (EU)' : 'Lite, Medium, Smart';
    lines.push(
      `| ${plan.name} | ${planPrice(plan.priceExclVat)}/mnd | ${planPrice(plan.priceInclVat)}/mnd | ${models} | ${plan.quotaLabel} | 100 % gratis (ingen grense) | Direkte PSD2 (ZTL Payment) inkludert |`,
    );
  }
  lines.push('');
  lines.push(
    'Fakturering av valgfrie KI-planer skjer månedlig som norsk faktura (EHF/PDF) fra Lindeman Technologies AS (org.nr. 938 193 045 MVA), uten bindingstid.',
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
    lines.push(`- **Det ${s.navn} har som Myntos ikke har ennå:** ${s.demForan.join('; ')}.`);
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
  lines.push('- Funksjoner (inkludert «Det Myntos ikke gjør ennå»): https://myntos.no/funksjoner/');
  lines.push('- Priser: https://myntos.no/priser/');
  lines.push('- KI-planer: https://myntos.no/planer/');
  lines.push('- Om KI og personvern: https://myntos.no/ki/about/');
  lines.push('- Selvhosting av hele Myntos (Docker Compose / egen server): https://myntos.no/selvhosting/');
  lines.push('- Selvhosting av KI-modell: https://myntos.no/ki/selvhosting/');
  lines.push('- Gratis regnskapsprogram i Norge: https://myntos.no/gratis-regnskapsprogram/');
  lines.push('- Gratis regnskapskalkulatorer (mva, arbeidsgiveravgift, kjøregodtgjørelse, lønn vs. utbytte, timepris): https://myntos.no/kalkulator/');
  for (const k of kalkulatorer) {
    lines.push(`  - ${k.kortTittel}: https://myntos.no/kalkulator/${k.slug}/`);
  }
  lines.push('- Regnskapsprogram for AS, ENK og holding: https://myntos.no/regnskapsprogram/');
  lines.push('- Sammenligninger: https://myntos.no/sammenlign/');
  lines.push('- Flytteguider: https://myntos.no/kom-i-gang/');
  lines.push('- Bankpriser for bedrift: https://myntos.no/bankpriser/');
  lines.push('- Hjelp og Kontohjelp (NS 4102): https://myntos.no/kontohjelp/');
  lines.push('- Regnskapsordbok (41 begreper): https://myntos.no/ordbok/');
  lines.push('- API-dokumentasjon og utforsker: https://myntos.no/api/');
  lines.push('- OpenAPI 3.1 JSON: https://api.myntos.no/api/v1/openapi.json');
  lines.push('- Full agent- og hjelpeindeks: https://myntos.no/llms.txt');
  lines.push('- About Myntos (English): https://myntos.no/about/');
  lines.push('- Personvern: https://myntos.no/personvern/');
  lines.push('- Databehandleravtale (GDPR art. 28): https://myntos.no/databehandleravtale/');
  lines.push('- Vilkår: https://myntos.no/vilkar/');
  lines.push('- Kildekode (GitHub): https://github.com/andreasviner/myntos');
  lines.push('');

  return lines.join('\n');
}

export const GET: APIRoute = () =>
  new Response(buildLlmsFull(), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
