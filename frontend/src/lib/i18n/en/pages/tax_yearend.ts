/**
 * English translations for tax, VAT, statutory filings, and year-end pages:
 * `/mva/`, `/mva-justeringer/`, `/toll-og-mva/`, `/skattemelding/`,
 * `/arsavslutning/`, `/aksjonaer/`, `/aarsregnskap/`, `/saft/`,
 * `/frister/`, `/meldinger/`, `/buskap/`, `/private-uttak/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { MVA_REG_EXACT } from './tax_yearend_mva_reg';

const NB_MONTHS_SHORT: Record<string, string> = {
  'jan.': 'Jan',
  'feb.': 'Feb',
  'mar.': 'Mar',
  'apr.': 'Apr',
  mai: 'May',
  'jun.': 'Jun',
  'jul.': 'Jul',
  'aug.': 'Aug',
  'sep.': 'Sep',
  'okt.': 'Oct',
  'nov.': 'Nov',
  'des.': 'Dec',
};

function translateDateSegment(text: string): string {
  return text
    .replace(/\b31\.\s*desember\b/gi, '31 December')
    .replace(
      /\b(\d{1,2})\.\s+(jan\.|feb\.|mar\.|apr\.|mai|jun\.|jul\.|aug\.|sep\.|okt\.|nov\.|des\.)\s+(\d{4})\b/gi,
      (_m, d, mon, y) => `${d} ${NB_MONTHS_SHORT[mon.toLowerCase()] ?? mon} ${y}`,
    );
}

function translateRegisterFacts(factsStr: string): string {
  return factsStr
    .split(' · ')
    .map((part) => {
      if (part.startsWith('Aksjekapital ')) return `Share capital ${part.slice(13)}`;
      const shares = /^(.+?) aksjer$/.exec(part);
      if (shares) return `${shares[1]} shares`;
      const par = /^([Pp])ålydende (.+?)( \(snitt\))?$/.exec(part);
      if (par) {
        const prefix = par[1] === 'P' ? 'Par value' : 'par value';
        return `${prefix} ${par[2]}${par[3] ? ' (avg.)' : ''}`;
      }
      if (part.startsWith('Stiftet ')) return `Incorporated ${translateDateSegment(part.slice(8))}`;
      return part;
    })
    .join(' · ');
}

const VAT_PERIOD_LOWER_EN: Record<string, string> = {
  månedlig: 'monthly',
  'annenhver måned (vanlig)': 'bi-monthly (standard)',
  'kvartalsvis (omvendt avgiftsplikt)': 'quarterly (reverse charge)',
  årlig: 'annual',
};

const VAT_CATEGORY_EN: Record<string, string> = {
  Primærnæring: 'Primary industry',
  'Alminnelig næring': 'General business',
  Alminnelig: 'General',
};

const PATTERNS: readonly PatternRule[] = [
  // Shared dynamic identifiers, years, vouchers & audit metadata
  {
    pattern: /^Org\.nr\.\s+(.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^(\d{4}) \(avsluttet\)$/,
    replace: '$1 (closed)',
  },
  {
    pattern: /^Regnskapsåret (\d{4})$/,
    replace: 'Financial year $1',
  },
  {
    pattern: /^Inntektsåret (\d{4})$/,
    replace: 'Income year $1',
  },
  {
    pattern: /^Selskapet har ikke noe regnskapsår for (\d{4}) i Myntos ennå\.$/,
    replace: 'This company does not have a financial year for $1 in Myntos yet.',
  },
  {
    pattern: /^Selskapet har ikke noe regnskapsår (\d{4}) i Myntos\.$/,
    replace: 'This company does not have a financial year $1 in Myntos.',
  },
  {
    pattern: /^Selskapet har ikke noe regnskap for (\d{4}) i Myntos\.$/,
    replace: 'This company has no accounting records for $1 in Myntos.',
  },
  {
    pattern: /^Ingen regnskapsår for (\d{4})$/,
    replace: 'No financial year for $1',
  },
  {
    pattern: /^Bytt til (\d{4}) →$/,
    replace: 'Switch to $1 →',
  },
  {
    pattern: /^← Bytt til (\d{4})$/,
    replace: '← Switch to $1',
  },
  {
    pattern: /^Bilag #(\d+)$/,
    replace: 'Voucher #$1',
  },
  {
    pattern: /^Ført som bilag (.+) og (.+)\.$/,
    replace: 'Posted as vouchers $1 and $2.',
  },
  {
    pattern: /^Ført som bilag (.+)\.$/,
    replace: 'Posted as voucher $1.',
  },
  {
    pattern: /^Bokført som bilag (.+)\.$/,
    replace: 'Posted as voucher $1.',
  },
  {
    pattern:
      /^Reversere terminflyttingen \((.+) og (.+)\)\? Begge bilag reverseres i sine terminer\.$/,
    replace:
      'Reverse the termin transfer ($1 and $2)? Both vouchers will be reversed in their respective periods.',
  },
  {
    pattern: /^Reversere bilag (.+)\? Begge står igjen i regnskapet\.$/,
    replace: 'Reverse voucher $1? Both vouchers will remain in the ledger.',
  },
  {
    pattern: /^Beregnet mva som flyttes: (.+)$/,
    replace: 'Calculated VAT to move: $1',
  },
  {
    pattern: /^Sats: (.+)$/,
    replace: 'Rate: $1',
  },
  {
    pattern: /^(.+) \((\d+)\. termin (\d{4})\)$/,
    replace: '$1 (Period $2 $3)',
  },
  {
    pattern: /^Reversering: (\d+)\. termin (\d{4})$/,
    replace: 'Reversal: Period $1 $2',
  },
  {
    pattern: /^(\d+)\. termin (\d{4})$/,
    replace: 'Period $1 $2',
  },
  {
    pattern: /^Kontrollert (.+?), sendt (.+?)(?: av (.+))?$/,
    replace: (_m, valAt, subAt, who) =>
      `Validated ${translateDateSegment(valAt)}, submitted ${translateDateSegment(subAt)}${who ? ` by ${who}` : ''}`,
  },
  {
    pattern: /^Kontrollert (.+)$/,
    replace: (_m, d) => `Validated ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Sendt (\d{4}-.+|\d{1,2}\..+)$/,
    replace: (_m, d) => `Submitted ${translateDateSegment(d)}`,
  },
  {
    pattern: /^sendt (.+)$/,
    replace: (_m, d) => `submitted ${translateDateSegment(d)}`,
  },
  {
    pattern: /^av (.+)$/,
    replace: 'by $1',
  },
  {
    pattern: /^Opprettet 01 Ordinære aksjer fra Brønnøysund: (.+)\.$/,
    replace: (_m, facts) =>
      `Created 01 Ordinary shares from Brønnøysund: ${translateRegisterFacts(facts)}.`,
  },
  {
    pattern: /^Oppdatert fra Brønnøysund: (.+)\.$/,
    replace: (_m, facts) => `Updated from Brønnøysund: ${translateRegisterFacts(facts)}.`,
  },
  {
    pattern: /^Opprettet (.+)$/,
    replace: (_m, d) => `Created ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Signert av (.+)$/,
    replace: 'Signed by $1',
  },
  {
    pattern: /^Feilmelding: (.+)$/,
    replace: 'Error message: $1',
  },
  {
    pattern: /^Konto (\d{4}(?:, \d{4})*)$/,
    replace: 'Account $1',
  },
  {
    pattern: /^Kontoer (\d{4}(?:, \d{4})*)$/,
    replace: 'Accounts $1',
  },
  {
    pattern: /^Kontoer: (.+)$/,
    replace: 'Accounts: $1',
  },
  {
    pattern: /^Gå til (.+)$/,
    replace: (_m, label) => {
      const map: Record<string, string> = {
        Årsavslutning: 'Year-end closing',
        Kontoplan: 'Chart of accounts',
        Selskapet: 'The company',
        'Anlegg og avskrivning': 'Fixed assets & depreciation',
      };
      return `Go to ${map[label] ?? label}`;
    },
  },
  {
    pattern:
      /^Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen\. Kontroller på nytt og send igjen\. Feilen: (.+)$/,
    replace:
      'Nothing was submitted: Altinn could not create the submission. Validate again and resubmit. Error: $1',
  },
  {
    pattern:
      /^Innsendingen stoppet underveis\. Se i innboksen til selskapet på altinn\.no om (meldingen|skattemeldingen) ligger der som sendt, før du prøver igjen\. Feilen: (.+)$/,
    replace: (_m, doc, err) =>
      `Submission was interrupted. Check the company inbox on altinn.no to see whether the ${
        doc === 'skattemeldingen' ? 'tax return' : 'return'
      } appears as submitted before trying again. Error: ${err}`,
  },

  // --- /mva/ ---
  {
    pattern: /^(\d+)\. termin$/,
    replace: 'Period $1',
  },
  {
    pattern: /^(.+?), ([^,]+?), fra og med (.+?)\.$/,
    replace: (_m, label, period, fromD) =>
      `${VAT_CATEGORY_EN[label] ?? label}, ${VAT_PERIOD_LOWER_EN[period] ?? period}, effective from ${translateDateSegment(fromD)}.`,
  },
  {
    pattern:
      /^(.+?) til (.+?)\. Frist for melding og betaling (.+?)\.$/,
    replace: (_m, d1, d2, dl) =>
      `${translateDateSegment(d1)} to ${translateDateSegment(d2)}. Filing and payment deadline: ${translateDateSegment(dl)}.`,
  },
  {
    pattern:
      /^((?:\d{1,2}\.?\s+(?:jan\.?|feb\.?|mar\.?|apr\.?|mai|may|jun\.?|jul\.?|aug\.?|sep\.?|okt\.?|oct\.?|nov\.?|des\.?|dec\.?)\s+\d{4}|\d{4}-\d{2}-\d{2})) til (.+)$/i,
    replace: (_m, d1, d2) => `${translateDateSegment(d1)} to ${translateDateSegment(d2)}`,
  },
  {
    pattern: /^(.+?) å betale$/,
    replace: '$1 payable',
  },
  {
    pattern: /^(.+?) til gode$/,
    replace: '$1 refundable',
  },
  {
    pattern: /^Kontroller og send mva-meldingen \((.+?) (å betale|til gode)\)$/,
    replace: (_m, amt, dir) =>
      `Validate and submit VAT return (${amt} ${dir === 'å betale' ? 'payable' : 'refundable'})`,
  },
  {
    pattern: /^Kontroller og send mva-meldingen \((.+)\)$/,
    replace: 'Validate and submit VAT return ($1)',
  },
  {
    pattern: /^Send inn mva-meldingen \((.+?) (å betale|til gode)\)$/,
    replace: (_m, amt, dir) =>
      `Submit VAT return (${amt} ${dir === 'å betale' ? 'payable' : 'refundable'})`,
  },
  {
    pattern: /^Send inn mva-meldingen \((.+)\)$/,
    replace: 'Submit VAT return ($1)',
  },
  {
    pattern: /^Henter innsendingsstatus for (\d{4}) …$/,
    replace: 'Fetching filing status for $1 …',
  },
  {
    pattern: /^Ingen terminer funnet for (\d{4})\.$/,
    replace: 'No VAT periods found for $1.',
  },
  {
    pattern: /^Ingen terminer å vise for (\d{4})\.$/,
    replace: 'No VAT periods to show for $1.',
  },
  {
    pattern: /^Innsendingsstatus for (\d{4}) fra Skatteetaten$/,
    replace: 'Filing status for $1 from Skatteetaten',
  },
  {
    pattern: /^Lokal innsendingsstatus for (\d{4}) fra Myntos$/,
    replace: 'Local filing status for $1 from Myntos',
  },
  {
    pattern: /^Kode (\d+): (.+)$/,
    replace: 'Code $1: $2',
  },
  {
    pattern: /^Kode (\d+):$/,
    replace: 'Code $1:',
  },
  {
    pattern:
      /^((?:Beløp |frist |til konto |KID ).+?)\.(?: (Betalingen føres som «Oppgjør av mva-melding til Skatteetaten»\.))?$/,
    replace: (_m, list, tail) => {
      const trList = list
        .split(', ')
        .map((part: string) => {
          if (part.startsWith('Beløp ')) return `Amount ${part.slice(6)}`;
          if (part.startsWith('frist ')) return `due ${translateDateSegment(part.slice(6))}`;
          if (part.startsWith('til konto ')) return `to account ${part.slice(10)}`;
          return part;
        })
        .join(', ');
      return tail
        ? `${trList}. The payment is posted as "VAT return settlement to Skatteetaten".`
        : `${trList}.`;
    },
  },
  {
    pattern: /^Beløp (.+)$/,
    replace: 'Amount $1',
  },
  {
    pattern: /^frist (.+)$/,
    replace: (_m, d) => `due ${translateDateSegment(d)}`,
  },
  {
    pattern: /^til konto (.+)$/,
    replace: 'to account $1',
  },
  {
    pattern: /^(Betalt|Tilbakebetalt) (.+?), bilag (.+)\.$/,
    replace: (_m, verb, date, vno) =>
      `${verb === 'Betalt' ? 'Paid' : 'Refunded'} ${translateDateSegment(date)}, voucher ${vno}.`,
  },
  {
    pattern:
      /^Meldingen og mva-kontoene 2700 og 2710 er ikke enige: de skiller seg med (.+)\.$/,
    replace:
      'The VAT return and VAT accounts 2700 and 2710 do not match: difference of $1.',
  },
  {
    pattern:
      /^Sendt fra et annet program (.+?), merket (.+?), angret (.+)$/,
    replace: (_m, filed, marked, undone) =>
      `Filed from another program ${translateDateSegment(filed)}, marked ${translateDateSegment(marked)}, undone ${translateDateSegment(undone)}`,
  },
  {
    pattern: /^Sendt fra et annet program (.+?), merket (.+)$/,
    replace: (_m, filed, marked) =>
      `Filed from another program ${translateDateSegment(filed)}, marked ${translateDateSegment(marked)}`,
  },
  {
    pattern:
      /^Merket som sendt fra et annet program (.+?)(?:, (.+?) (å betale|til gode))?\. Myntos kontrollerer og sender ikke terminen mens merkingen står\.$/,
    replace: (_m, date, amt, dir) => {
      const base = amt
        ? `Marked as filed from another program ${translateDateSegment(date)}, ${amt} ${dir === 'å betale' ? 'payable' : 'refundable'}.`
        : `Marked as filed from another program ${translateDateSegment(date)}.`;
      return `${base} Myntos does not validate or submit the period while this mark is active.`;
    },
  },
  {
    pattern:
      /^Merket som sendt fra et annet program (.+?), (.+?) (å betale|til gode)\.$/,
    replace: (_m, date, amt, dir) =>
      `Marked as filed from another program ${translateDateSegment(date)}, ${amt} ${
        dir === 'å betale' ? 'payable' : 'refundable'
      }.`,
  },
  {
    pattern: /^Merket som sendt fra et annet program (.+?)\.$/,
    replace: (_m, date) => `Marked as filed from another program ${translateDateSegment(date)}.`,
  },
  {
    pattern:
      /^Myntos kommer til (.+?) (å betale|til gode), (.+?) (mer|mindre) enn det som ble sendt\. Se etter bilag som mangler eller er ført ulikt i de to programmene\.$/,
    replace: (_m, amt, dir, diff, cmp) =>
      `Myntos calculates ${amt} ${dir === 'å betale' ? 'payable' : 'refundable'}, ${diff} ${cmp === 'mer' ? 'more' : 'less'} than what was submitted. Check for missing vouchers or vouchers posted differently in the two systems.`,
  },
  {
    pattern:
      /^Det forrige programmet førte et mva-oppgjør for terminen \(bilag (.+?), (.+?)\): utgående (.+?), inngående (.+?), (.+?) (å betale|til gode)\. (Det stemmer med Myntos\. Ble terminen sendt derfra, merk den\.|Det stemmer ikke helt med Myntos\. Ble terminen sendt derfra, merk den, og se på forskjellen\.)$/,
    replace: (_m, vno, dt, outVat, inVat, amt, dir, tail) => {
      const enTail = tail.startsWith('Det stemmer med Myntos')
        ? 'This matches Myntos. If the period was filed from there, mark it.'
        : 'This does not quite match Myntos. If the period was filed from there, mark it and review the difference.';
      return `The previous system posted a VAT settlement for this period (voucher ${vno}, ${translateDateSegment(dt)}): output ${outVat}, input ${inVat}, ${amt} ${dir === 'å betale' ? 'payable' : 'refundable'}. ${enTail}`;
    },
  },
  {
    pattern:
      /^Innsendingen ble satt på pause fordi Skatteetaten ga merknader \((.+)\)\. Ingenting er sendt inn ennå\. Se over funnene under, legg eventuelt til en merknad og kontroller på nytt, eller bekreft under hvis du likevel vil sende meldingen\.$/,
    replace:
      'Submission was paused because Skatteetaten returned remarks ($1). Nothing has been submitted yet. Review the findings below, optionally add a note and validate again, or confirm below if you still want to submit the return.',
  },
  {
    pattern:
      /^Skatteetaten sier «(.+)»\. Meldingen kan sendes, men den kan bli fulgt opp\.$/,
    replace:
      'Skatteetaten reports "$1". The return can be submitted, but may be subject to follow-up.',
  },
  {
    pattern: /^(Registrert|Ikke registrert) i Merverdiavgiftsregisteret · (.+)$/,
    replace: (_m, status, rest) => {
      const enStatus =
        status === 'Registrert'
          ? 'Registered in the VAT Register'
          : 'Not registered in the VAT Register';
      const enRest = rest
        .split(' · ')
        .map((part: string) => {
          if (part.startsWith('registrert ')) {
            return `registered ${translateDateSegment(part.slice(11))}`;
          }
          if (part.startsWith('slettet ')) {
            return `deregistered ${translateDateSegment(part.slice(8))}`;
          }
          if (part.startsWith('kategori: ')) {
            const cat = part.slice(10);
            return `category: ${VAT_CATEGORY_EN[cat] ?? cat}`;
          }
          if (part.startsWith('termin: ')) {
            const per = part.slice(8);
            const enPer = per.replace(/\b(\d+) måneder\b/, '$1 months').replace(/\b1 måned\b/, '1 month');
            return `period: ${VAT_PERIOD_LOWER_EN[per.toLowerCase()] ?? enPer}`;
          }
          return part;
        })
        .join(' · ');
      return `${enStatus} · ${enRest}`;
    },
  },
  {
    pattern: /^registrert (.+)$/,
    replace: (_m, d) => `registered ${translateDateSegment(d)}`,
  },
  {
    pattern: /^slettet (.+)$/,
    replace: (_m, d) => `deregistered ${translateDateSegment(d)}`,
  },
  {
    pattern: /^termin: (.+)$/,
    replace: 'period: $1',
  },
  {
    pattern: /^kategori: (.+)$/,
    replace: 'category: $1',
  },
  {
    pattern: /^(\d+) advars(?:el|ler) og (\d+) merknad(?:er)?$/,
    replace: (_m, w, n) =>
      `${w} ${w === '1' ? 'warning' : 'warnings'} and ${n} ${n === '1' ? 'note' : 'notes'}`,
  },
  {
    pattern: /^(\d+) advars(?:el|ler)$/,
    replace: (_m, w) => `${w} ${w === '1' ? 'warning' : 'warnings'}`,
  },
  {
    pattern: /^(\d+) merknad(?:er)?$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'note' : 'notes'}`,
  },
  {
    pattern:
      /^Ingen tidligere terminer å sammenligne med\. Saldo på 2740 Oppgjørskonto mva: (.+)\.$/,
    replace:
      'No previous VAT periods to compare with. Balance on 2740 VAT settlement account: $1.',
  },
  {
    pattern:
      /^Sammenlignet med (\d+) tidligere termin(?:er)?\. Saldo på 2740 Oppgjørskonto mva: (.+)\.$/,
    replace: (_m, count, bal) =>
      `Compared with ${count} previous VAT ${
        count === '1' ? 'period' : 'periods'
      }. Balance on 2740 VAT settlement account: ${bal}.`,
  },
  {
    pattern:
      /^Det som alt er betalt for terminen er trukket fra: (.+?) (gjenstår å betale|skal tilbake til selskapet)\.$/,
    replace: (_m, amt, dir) =>
      `Amounts already paid for the period have been deducted: ${amt} ${
        dir === 'gjenstår å betale' ? 'remains payable' : 'is to be refunded to the company'
      }.`,
  },
  {
    pattern:
      /^Jeg har gått gjennom tallene og vil kontrollere og sende mva-meldingen for (.+) \(([^)]+)\), (.+): (.+?) (å betale|til gode)\.$/,
    replace: (_m, name, orgnr, period, amt, dir) =>
      `I have reviewed the figures and want to validate and submit the VAT return for ${name} (${orgnr}), ${period}: ${amt} ${
        dir === 'å betale' ? 'payable' : 'refundable'
      }.`,
  },
  {
    pattern: /^Jeg har gått gjennom tallene og vil kontrollere og sende mva-meldingen for (.+)$/,
    replace: 'I have reviewed the figures and want to validate and submit the VAT return for $1',
  },
  {
    pattern:
      /^Jeg har gått gjennom meldingen og vil sende den inn for (.+) \(([^)]+)\), (.+): (.+?) (å betale|til gode)\.$/,
    replace: (_m, name, orgnr, period, amt, dir) =>
      `I have reviewed the VAT return and want to submit it for ${name} (${orgnr}), ${period}: ${amt} ${
        dir === 'å betale' ? 'payable' : 'refundable'
      }.`,
  },
  {
    pattern: /^Jeg har gått gjennom meldingen og vil sende den inn for (.+)$/,
    replace: 'I have reviewed the VAT return and want to submit it for $1',
  },
  {
    pattern: /^Kilder: (.+)$/,
    replace: 'Sources: $1',
  },
  {
    pattern: /^Merk (\d+) (termin|terminer) som levert fra annet program$/,
    replace: (_m, count) =>
      `Mark ${count} ${count === '1' ? 'period' : 'periods'} as filed from another program`,
  },
  {
    pattern: /^Sjekker leverte terminer i Altinn for (\d{4}) …$/,
    replace: 'Checking submitted VAT periods in Altinn for $1 …',
  },
  {
    pattern: /^Merker leverte terminer for (\d{4}) …$/,
    replace: 'Marking submitted VAT periods for $1 …',
  },
  {
    pattern: /^Kode (\d+)$/,
    replace: 'Code $1',
  },
  {
    pattern: /^(.+): XML viser (.+), Myntos viser (.+)\.$/,
    replace: '$1: XML shows $2, Myntos shows $3.',
  },
  {
    pattern: /^Sendt dato (.+?)\. Beløpene stemmer overens\.$/,
    replace: (_m, d) => `Submission date ${translateDateSegment(d)}. The amounts match.`,
  },
  {
    pattern: /^Sendt dato (.+?)\. Avvik på (.+) mellom XML og Myntos\.$/,
    replace: (_m, d, diff) =>
      `Submission date ${translateDateSegment(d)}. Discrepancy of ${diff} between XML and Myntos.`,
  },
  {
    pattern:
      /^Fant (\d+) leverte? (termin|terminer) i Altinn for (\d{4}) som kan merkes som sendt fra et annet program\.$/,
    replace: (_m, count, _unit, yr) =>
      `Found ${count} submitted ${count === '1' ? 'period' : 'periods'} in Altinn for ${yr} that can be marked as filed from another program.`,
  },
  {
    pattern: /^Merket (\d+) (termin|terminer) for (\d{4}) som sendt fra et annet program\.$/,
    replace: (_m, count, _unit, yr) =>
      `Marked ${count} ${count === '1' ? 'period' : 'periods'} for ${yr} as filed from another program.`,
  },
  {
    pattern: /^Alle leverte terminer(?: i Altinn)? for (\d{4}) er allerede lukket i Myntos\.$/,
    replace: 'All submitted VAT periods in Altinn for $1 are already closed in Myntos.',
  },
  {
    pattern: /^Ingen leverte mva-meldinger funnet i Altinn for (\d{4})\.$/,
    replace: 'No submitted VAT returns found in Altinn for $1.',
  },

  // --- /toll-og-mva/ ---
  {
    pattern: /^(\d+) fakt\. \/ (\d+) kred\.$/,
    replace: '$1 inv. / $2 cred.',
  },
  {
    pattern: /^Deklarasjon (.+) bokført som bilag (.+)\.$/,
    replace: 'Declaration $1 posted as voucher $2.',
  },
  {
    pattern: /^Fiskerioppgjør bokført som bilag (.+)\.$/,
    replace: 'Fisheries settlement posted as voucher $1.',
  },
  {
    pattern: /^Tolldeklarasjon (.+) registrert \(mva (.+)\)\.$/,
    replace: 'Customs declaration $1 registered (VAT $2).',
  },
  {
    pattern:
      /^Forhåndsvisning \((.+)\): (\d+) rader, (\d+) (?:duplikater|hoppet over), (\d+) feil\.$/,
    replace: 'Preview ($1): $2 rows, $3 skipped, $4 errors.',
  },
  {
    pattern:
      /^Importerte (\d+) tolldeklarasjoner \((\d+) hoppet over, (\d+) feil\)\.$/,
    replace: 'Imported $1 customs declarations ($2 skipped, $3 errors).',
  },
  {
    pattern: /^Tidsrom: (.+?) til (.+?) \((\d+) av (\d+) meldinger kontrollert\)$/,
    replace: (_m, d1: string, d2: string, checked: string, found: string) =>
      `Period: ${translateDateSegment(d1)} to ${translateDateSegment(d2)} (${checked} of ${found} messages checked)`,
  },
  {
    pattern:
      /^Fant (\d+) nye tolldeklarasjoner klare for import fra Altinn\.( Hentingen er begrenset til 24 meldinger per kjøring; snevre inn tidsrommet for å hente resten\.)?$/,
    replace: (_m, count: string, cap?: string) =>
      `Found ${count} new customs ${count === '1' ? 'declaration' : 'declarations'} ready to import from Altinn.${
        cap ? ' Each fetch is limited to 24 messages; narrow the date range to fetch the rest.' : ''
      }`,
  },
  {
    pattern:
      /^Importerte (\d+) tolldeklarasjoner fra Tolletaten via Altinn\.( Hentingen er begrenset til 24 meldinger per kjøring; snevre inn tidsrommet for å hente resten\.)?$/,
    replace: (_m, count: string, cap?: string) =>
      `Imported ${count} customs ${count === '1' ? 'declaration' : 'declarations'} from Norwegian Customs via Altinn.${
        cap ? ' Each fetch is limited to 24 messages; narrow the date range to fetch the rest.' : ''
      }`,
  },
  {
    pattern:
      /^(.+?) Hentingen er begrenset til 24 meldinger per kjøring; snevre inn tidsrommet for å hente resten\.$/,
    replace: (_m, head: string) =>
      `${EXACT[head] ?? head} Each fetch is limited to 24 messages; narrow the date range to fetch the rest.`,
  },
  {
    pattern: /^Fradragsberettiget mva \(kode (.+)\)$/,
    replace: 'Deductible VAT (code $1)',
  },
  {
    pattern: /^Utgående mva \(kode (.+)\)$/,
    replace: 'Output VAT (code $1)',
  },
  {
    pattern: /^Lagret næring- og kommunetilknytning på driftsmiddel #(\d+)\.$/,
    replace: 'Saved industry and municipality mapping on fixed asset #$1.',
  },
  {
    pattern: /^Rad (\d+): (.+) – (.+)$/,
    replace: 'Row $1: $2 – $3',
  },
  {
    pattern: /^Rad (\d+): (.+)$/,
    replace: (_m, n: string, rest: string) =>
      `Row ${n}: ${rest === '(mangler nr)' ? '(missing no.)' : rest}`,
  },
  {
    pattern: /^ugyldig eller manglende dato for (.+)$/,
    replace: 'Invalid or missing date for $1',
  },
  {
    pattern: /^ugyldig tollverdi for (.+)$/,
    replace: 'Invalid customs value for $1',
  },
  {
    pattern: /^ugyldig frakt\/toll-beløp for (.+)$/,
    replace: 'Invalid freight/duty amount for $1',
  },
  {
    pattern: /^ugyldig mva-kode (.+) for (.+)$/,
    replace: 'Invalid VAT code $1 for $2',
  },
  {
    pattern: /^ZIP-filen inneholder for mange filer \(maks (\d+)\)$/,
    replace: 'The ZIP archive contains too many files (max $1)',
  },
  {
    pattern: /^kunne ikke lese XML-filen fra Tolletaten: (.+)$/,
    replace: 'Could not read the XML file from Norwegian Customs: $1',
  },
  {
    pattern: /^Ugyldig beløp på trekk «(.+)»\.$/,
    replace: 'Invalid amount for deduction "$1".',
  },

  // --- /skattemelding/ ---
  {
    pattern: /^Skatteetaten har regnet ut skatten til (.+)\.$/,
    replace: 'Skatteetaten has calculated the tax to be $1.',
  },
  {
    pattern: /^Skattemessig resultat (.+)$/,
    replace: 'Taxable income $1',
  },
  {
    pattern: /^beregnet skatt (.+)$/,
    replace: 'calculated tax $1',
  },
  {
    pattern: /^utbetalt til aksjonærene (.+)$/,
    replace: 'paid out to shareholders $1',
  },
  {
    pattern: /^Svar fra Skatteetaten: (.+)$/,
    replace: 'Response from Skatteetaten: $1',
  },
  {
    pattern:
      /^Skatteetaten fylte inn (\d+) verdier selv, som summer og resultater\. Det er som det skal være: Myntos sender aldri det Skatteetaten regner ut\.$/,
    replace:
      'Skatteetaten populated $1 derived values itself, such as totals and net income. This is expected: Myntos never submits values that Skatteetaten calculates.',
  },
  {
    pattern:
      /^Skatteetaten fylte inn (\d+) verdier selv, som summer og resultater\.$/,
    replace:
      'Skatteetaten populated $1 derived values itself, such as totals and net income.',
  },
  {
    pattern:
      /^Skatteetaten ville avvist skattemeldingen(?: \((.+)\))?\. Rett det kontrollen peker på, og kontroller på nytt\.$/,
    replace: (_m, reasons) =>
      `Skatteetaten would reject the tax return${reasons ? ` (${reasons})` : ''}. Fix what the validation flagged and validate again.`,
  },
  {
    pattern: /^(.+?): sendt (.+?), Skatteetaten kom til (.+)$/,
    replace: (_m, head, rec, comp) =>
      `${head}: sent ${rec === 'ingenting' ? 'nothing' : rec}, Skatteetaten calculated ${comp === 'ingenting' ? 'nothing' : comp}`,
  },
  {
    pattern: /^Skjermingsfradrag \((.+) %\)$/,
    replace: 'Shielding deduction ($1%)',
  },
  {
    pattern: /^(.+) \(trekkes fra\)$/,
    replace: '$1 (deducted)',
  },
  {
    pattern:
      /^Næringsspesifikasjonen for (\d{4}) er sendt til din personlige skattemelding\. Åpne skattemeldingen på skatteetaten\.no for å se over lønn, bank, lån og private fradrag, og trykk «Lever» der for å fullføre innleveringen\.$/,
    replace:
      'The business specification for $1 has been sent to your personal tax return. Open your tax return at skatteetaten.no to review salary, bank, loans, and personal deductions, then click "Submit" there to complete filing.',
  },
  {
    pattern:
      /^Næringsspesifikasjonen for (\d{4}) er sendt til din personlige skattemelding\.$/,
    replace:
      'The business specification for $1 has been sent to your personal tax return.',
  },
  {
    pattern: /^Vedlegget «(.+)» er lagt ved for (\d{4})\.$/,
    replace: 'Attachment "$1" added for $2.',
  },
  {
    pattern:
      /^Året er ikke over\. Skattemeldingen kan kontrolleres fra (.+?)\.$/,
    replace: (_m, d) =>
      `The year has not ended yet. The tax return can be validated from ${translateDateSegment(d)}.`,
  },
  {
    pattern:
      /^Skatteetaten kontrollerer den store skattemeldingen asynkront \(jobb (.+?), status: (.+?)\)\. Siden oppdaterer seg automatisk når svaret er klart\.$/,
    replace:
      'Skatteetaten is validating this large tax return asynchronously (job $1, status: $2). The page will refresh automatically once the response is ready.',
  },
  {
    pattern:
      /^Skatteetaten kontrollerer den store skattemeldingen asynkront \(jobb (.+), status: (.+)\)\.$/,
    replace:
      'Skatteetaten is validating this large tax return asynchronously (job $1, status: $2).',
  },
  {
    pattern:
      /^Selskapet har ikke noe regnskapsår for (\d{4}) i Myntos ennå\. Velg et annet inntektsår for å se skattemeldingen\.$/,
    replace:
      'This company does not have a financial year for $1 in Myntos yet. Select another income year to view the tax return.',
  },
  {
    pattern:
      /^Verdiene i balansen per (.+?), i hele kroner\. Fast eiendom og aksjer registreres med skattemessig formuesverdi under$/,
    replace: (_m, d) =>
      `Balance sheet values as of ${translateDateSegment(d)}, in whole NOK. Real property and shares are recorded at tax wealth value under`,
  },
  {
    pattern:
      /^Skattemeldingen er større enn grenseverdien for synkron kontroll \((.+)\) og kontrolleres asynkront hos Skatteetaten \(jobb (.+)\)\. Vi sjekker status automatisk\.$/,
    replace:
      'This tax return exceeds the threshold for synchronous validation ($1) and is being validated asynchronously by Skatteetaten (job $2). Status is checked automatically.',
  },
  {
    pattern: /^Aktiv: utgående saldo (.+) \(effekt (.+)\)$/,
    replace: 'Active: closing balance $1 (tax effect $2)',
  },
  {
    pattern: /^Fordeling \(ektefelle (.+) %\)$/,
    replace: 'Split (spouse $1%)',
  },
  {
    pattern: /^Innehaver (.+), ektefelle (.+)$/,
    replace: 'Owner $1, spouse $2',
  },
  {
    pattern:
      /^Selskapet er oppløst, og regnskapet sluttet (.+?)\. Skattemeldingen for (\d{4}) sendes nå, merket som fullt avviklet i inntektsåret, med det aksjonærene fikk utbetalt\.$/,
    replace: (_m, d, yr) =>
      `The company is dissolved, and the accounts ended on ${translateDateSegment(d)}. The tax return for ${yr} is submitted now, marked as fully liquidated in the income year, including the payout to shareholders.`,
  },
  {
    pattern:
      /^Jeg har gått gjennom næringsspesifikasjonen for (.+) \(([^)]+)\), inntektsåret (\d{4}), og vil sende den til min personlige skattemelding (som komplett personlig skattemelding|som næringsdel \(fullføres på skatteetaten\.no\)): skattemessig resultat (.+)\.$/,
    replace: (_m, name, orgnr, yr, mode, res) =>
      `I have reviewed the business specification for ${name} (${orgnr}), income year ${yr}, and want to submit it to my personal tax return ${
        mode === 'som komplett personlig skattemelding'
          ? 'as a complete personal tax return'
          : 'as the business section (to be finalised on skatteetaten.no)'
      }: taxable income ${res}.`,
  },
  {
    pattern:
      /^Jeg har gått gjennom skattemeldingen og vil sende den inn for (.+) \(([^)]+)\), inntektsåret (\d{4})( som forhåndsfastsetting)?: skattemessig resultat (.+?)(?:, utbetalt til aksjonærene (.+))?\.$/,
    replace: (_m, name, orgnr, yr, advance, res, payout) =>
      `I have reviewed the tax return and want to submit it for ${name} (${orgnr}), income year ${yr}${
        advance ? ' as an advance assessment' : ''
      }: taxable income ${res}${payout ? `, paid out to shareholders ${payout}` : ''}.`,
  },
  {
    pattern:
      /^Jeg har gått gjennom skattemeldingen og vil sende den inn for (.+)$/,
    replace: 'I have reviewed the tax return and want to submit it for $1',
  },
  {
    pattern: /^Jeg har gått gjennom næringsspesifikasjonen for (.+)$/,
    replace: 'I have reviewed the business specification for $1',
  },

  // --- /arsavslutning/ ---
  {
    pattern: /^Avslutt (\d{4})$/,
    replace: 'Close $1',
  },
  {
    pattern: /^Avslutte (\d{4})$/,
    replace: 'Closing $1',
  },
  {
    pattern: /^Regnskapsåret (\d{4}) er avsluttet$/,
    replace: 'Financial year $1 is closed',
  },
  {
    pattern: /^Regnskapsåret (\d{4}) er avsluttet\.$/,
    replace: 'Financial year $1 has been closed.',
  },
  {
    pattern:
      /^Regnskapsåret (\d{4}) er avsluttet, og (\d{4}) er åpnet\.$/,
    replace: 'Financial year $1 has been closed, and $2 has been opened.',
  },
  {
    pattern:
      /^Regnskapsåret (\d{4}) er gjenåpnet\. Avslutningen er reversert\.$/,
    replace:
      'Financial year $1 has been reopened. The closing entry has been reversed.',
  },
  {
    pattern: /^Avsluttet (.+)\.$/,
    replace: 'Closed $1.',
  },
  {
    pattern: /^Balanseført utsatt skatt \(2120\): (.+)\.$/,
    replace: 'Recognised deferred tax liability (2120): $1.',
  },
  {
    pattern: /^Balanseført utsatt skattefordel \(1070\): (.+)\.$/,
    replace: 'Recognised deferred tax asset (1070): $1.',
  },
  {
    pattern: /^Årets endring på 8320: (.+)\.$/,
    replace: 'Change for the year on account 8320: $1.',
  },
  {
    pattern: /^Regnskapet for (\d{4}) løper igjen til 31\. desember\.$/,
    replace: 'The accounts for $1 once again run through 31 December.',
  },
  {
    pattern:
      /^Regnskapet slutter (.+?)\. Avslutt året, og send så skattemeldingen som forhåndsfastsetting\.$/,
    replace: (_m, d) =>
      `The accounts end on ${translateDateSegment(d)}. Close the year, then submit the tax return as an advance assessment.`,
  },
  {
    pattern:
      /^Selskapet er oppløst, og regnskapet slutter (.+?)\. Ingenting kan føres etter det, og det åpnes ikke noe nytt år\.$/,
    replace: (_m, d) =>
      `The company is dissolved, and the accounts end on ${translateDateSegment(d)}. Nothing can be posted after that date, and no new financial year will be opened.`,
  },
  {
    pattern: /^Dette blir ført per (.+?)\.?$/,
    replace: (_m, d) => `This will be posted as of ${translateDateSegment(d)}`,
  },
  {
    pattern: /^(.+?): avsluttet, årsresultat (.+)$/,
    replace: '$1: closed, net profit $2',
  },
  {
    pattern: /^(.+?): gjenåpnet\. «(.*)»$/,
    replace: '$1: reopened. "$2"',
  },
  {
    pattern: /^(.+?): regnskapet avsluttet ved oppløsning\.(?: (.*))?$/,
    replace: (_m, w, r) => `${w}: accounts closed upon dissolution.${r ? ` ${r}` : ''}`,
  },
  {
    pattern: /^(.+?): avslutningen ved oppløsning angret\.(?: (.*))?$/,
    replace: (_m, w, r) => `${w}: dissolution closing undone.${r ? ` ${r}` : ''}`,
  },

  // --- /aksjonaer/ ---
  {
    pattern: /^Aksjekapital og aksjeklasser for (\d{4})$/,
    replace: 'Share capital and share classes for $1',
  },
  {
    pattern: /^Aksjekapital 31\.12\.(\d{4})$/,
    replace: 'Share capital 31.12.$1',
  },
  {
    pattern: /^Aksjekapital 01\.01: (.+) · 31\.12: (.+)\.$/,
    replace: 'Share capital 01.01: $1 · 31.12: $2.',
  },
  {
    pattern: /^Brønnøysund: (.+)\. Legg til eierne under for å registrere stiftelsen\.$/,
    replace: (_m, facts) =>
      `Brønnøysund: ${translateRegisterFacts(facts)}. Add the owners below to record the incorporation.`,
  },
  {
    pattern: /^Brønnøysund: (.+)\.$/,
    replace: (_m, facts) => `Brønnøysund: ${translateRegisterFacts(facts)}.`,
  },
  {
    pattern: /^Brønnøysund: (.+)$/,
    replace: (_m, facts) => `Brønnøysund: ${translateRegisterFacts(facts)}`,
  },
  {
    pattern: /^Brønnøysundregistrene: (.+)$/,
    replace: (_m, facts) => `Brønnøysund Register Centre: ${translateRegisterFacts(facts)}`,
  },
  {
    pattern: /^Brønnøysund oppdatert (.+)$/,
    replace: (_m, d) => `Brønnøysund updated ${translateDateSegment(d)}`,
  },
  {
    pattern: /^(.+) \(fra Brønnøysund\)\. Legg til eierne under for å registrere stiftelsen\.$/,
    replace: (_m, facts) =>
      `${translateRegisterFacts(facts)} (from Brønnøysund). Add the owners below to record the incorporation.`,
  },
  {
    pattern: /^(.+) \(fra Brønnøysund\)\. Klar til å registrere stiftelsen\.$/,
    replace: (_m, facts) =>
      `${translateRegisterFacts(facts)} (from Brønnøysund). Ready to record the incorporation.`,
  },
  {
    pattern:
      /^Utbytte på (.+) \(vedtatt (.+)\) er ført i regnskapet, men ikke lagt inn i aksjonærregisteroppgaven ennå\.$/,
    replace: (_m, amt, d) =>
      `A dividend of ${amt} (resolved ${translateDateSegment(d)}) is booked in the ledger, but not yet added to the shareholder register return.`,
  },
  {
    pattern: /^Stiftet i (\d{4})\. Legg til eierne under for å registrere stiftelsen\.$/,
    replace: 'Incorporated in $1. Add the owners below to record the incorporation.',
  },
  {
    pattern:
      /^Stiftet før (\d{4})\. Koble til Altinn for å hente fjorårets aksjeeierbok automatisk fra Skatteetaten, eller legg til eierne under\.$/,
    replace:
      "Incorporated before $1. Connect Altinn to fetch last year's shareholder register automatically from Skatteetaten, or add the owners below.",
  },
  {
    pattern: /^Pålydende (.+)$/,
    replace: 'Par value $1',
  },
  {
    pattern: /^(\d+) aksjeklasser · (.+)$/,
    replace: '$1 share classes · $2',
  },
  {
    pattern: /^(\d+) aksjeklasser$/,
    replace: '$1 share classes',
  },
  {
    pattern: /^(\d{2}) Ordinære aksjer · (.+) aksjer · (.+)$/,
    replace: '$1 Ordinary shares · $2 shares · $3',
  },
  {
    pattern: /^(\d{2}) (.+) · (.+) aksjer · (.+)$/,
    replace: '$1 $2 · $3 shares · $4',
  },
  {
    pattern: /^(\d+) underskjemaer$/,
    replace: '$1 sub-forms',
  },
  {
    pattern: /^1 hendelse · (.+)$/,
    replace: (_m, ev: string) => `1 event · ${EXACT[ev] ?? ev}`,
  },
  {
    pattern: /^(\d+) hendelser$/,
    replace: '$1 events',
  },
  {
    pattern: /^Kontakt til Skatteetaten: (.+)$/,
    replace: 'Contact for Skatteetaten: $1',
  },
  {
    pattern: /^Hovedskjema (\d{2}) \(XML\)$/,
    replace: 'Main form $1 (XML)',
  },
  {
    pattern: /^Underskjema: (.+)$/,
    replace: 'Sub-form: $1',
  },
  {
    pattern: /^Tidligere innsendinger \((\d+)\)$/,
    replace: 'Previous submissions ($1)',
  },
  {
    pattern:
      /^Hentet (\d+) aksjeklasse\(r\) og (\d+) aksjonær\(er\) fra fjorårets oppgave hos Skatteetaten\.$/,
    replace:
      "Fetched $1 share class(es) and $2 shareholder(s) from last year's return at Skatteetaten.",
  },
  {
    pattern: /^Hentet fra Brønnøysund: (.+)$/,
    replace: 'Fetched from Brønnøysund: $1',
  },
  {
    pattern: /^Aksjeklasse (\S+)$/,
    replace: 'Share class $1',
  },
  {
    pattern: /^Inngående aksjer i (.+)$/,
    replace: 'Opening shares in $1',
  },
  {
    pattern: /^Rediger aksjeklasse (\d{2}) Ordinære aksjer$/,
    replace: 'Edit share class $1 Ordinary shares',
  },
  {
    pattern: /^Rediger aksjeklasse (.+)$/,
    replace: 'Edit share class $1',
  },
  {
    pattern: /^Rediger (.+)$/,
    replace: 'Edit $1',
  },
  {
    pattern: /^(.+) \(egne aksjer\)$/,
    replace: '$1 (treasury shares)',
  },
  {
    pattern: /^(.+) \((\d+) aksjonærer\)$/,
    replace: '$1 ($2 shareholders)',
  },
  {
    pattern: /^(.+) aksjer$/,
    replace: '$1 shares',
  },
  {
    pattern: /^RF-1086 for (\d{4}) · Aksjeklasse (.+) \((\d+) underskjemaer\)$/,
    replace: 'RF-1086 for $1 · Share class $2 ($3 sub-forms)',
  },
  {
    pattern: /^Forsendelse: (.+)$/,
    replace: 'Submission ID: $1',
  },
  {
    pattern: /^Leveransereferanse: (.+)$/,
    replace: 'Delivery reference: $1',
  },
  {
    pattern: /^Utenlandsk \(([A-Z]{2})\)$/,
    replace: 'Foreign ($1)',
  },
  {
    pattern:
      /^Importerte (\d+) aksjeklasse\(r\) og (\d+) aksjonær\(er\) fra Skatteetaten\.$/,
    replace: 'Imported $1 share class(es) and $2 shareholder(s) from Skatteetaten.',
  },
  {
    pattern:
      /^Ingen aksjeklasse registrert ennå\. Selskapet ble stiftet i (\d{4}), så legg til 01 Ordinære aksjer med 0 i inngående balanse og registrer stiftelsen under\.$/,
    replace:
      'No share class registered yet. The company was incorporated in $1, so add 01 Ordinary shares with 0 opening balance and record the incorporation below.',
  },
  {
    pattern:
      /^Selskapet ble stiftet i (\d{4}), så inngående balanse 01\.01 skal være 0\. Opprett 01 Ordinære aksjer, legg til aksjonærene under og bruk deretter den forhåndsutfylte stiftelseshendelsen\. Brønnøysund oppgir ikke aksjonærer, eventuelle flere aksjeklasser eller overkurs\.$/,
    replace:
      'The company was incorporated in $1, so the 01.01 opening balance must be 0. Create 01 Ordinary shares, add the shareholders below, and then use the pre-filled incorporation event. Brønnøysund does not list shareholders, multiple share classes, or share premium.',
  },
  {
    pattern:
      /^Selskapet ble stiftet før (\d{4})\. Hent helst fjorårets oppgave fra Skatteetaten eller importer XML\/ZIP for å få med alle aksjonærer og innbetalt overkurs\. Du kan også forhåndsutfylle 01 Ordinære aksjer med aksjekapitalen fra Brønnøysund\.$/,
    replace:
      "The company was incorporated before $1. Preferably fetch last year's return from Skatteetaten or import XML/ZIP to include all shareholders and paid-in share premium. You can also pre-fill 01 Ordinary shares with share capital from Brønnøysund.",
  },
  {
    pattern:
      /^Selskapet ble stiftet før (\d{4})\. Hent helst fjorårets oppgave fra Skatteetaten eller importer XML\/ZIP, eller legg inn aksjeklassene manuelt \(Brønnøysund oppgir bare samlet aksjekapital\)\.$/,
    replace:
      "The company was incorporated before $1. Preferably fetch last year's return from Skatteetaten or import XML/ZIP, or add the share classes manually (Brønnøysund only reports total share capital).",
  },
  {
    pattern:
      /^Ikke tilgjengelig – selskapet ble stiftet i (\d{4})\.$/,
    replace: 'Unavailable – the company was incorporated in $1.',
  },
  {
    pattern:
      /^Ikke tilgjengelig – selskapet ble stiftet i (\d{4}) og har ingen tidligere oppgave hos Skatteetaten\.$/,
    replace:
      'Unavailable – the company was incorporated in $1 and has no prior return on file with Skatteetaten.',
  },
  {
    pattern:
      /^Skatteetaten har ingen tidligere aksjonærregisteroppgave å hente for (\d{4})\.$/,
    replace: 'Skatteetaten has no prior shareholder register return to fetch for $1.',
  },
  {
    pattern: /^Opprettet 01 Ordinære aksjer fra Brønnøysund: (.+)\.$/,
    replace: 'Created 01 Ordinary shares from Brønnøysund: $1.',
  },
  {
    pattern: /^Oppdatert fra Brønnøysund: (.+)\.$/,
    replace: 'Updated from Brønnøysund: $1.',
  },
  {
    pattern:
      /^Stiftet i (\d{4}) \(0 kr per 01\.01\)\. Opprett 01 Ordinære aksjer, legg til eierne og registrer stiftelsen under\.$/,
    replace:
      'Incorporated in $1 (NOK 0 on 01.01). Create 01 Ordinary shares, add the owners, and record the incorporation below.',
  },
  {
    pattern:
      /^Stiftet før (\d{4})\. Hent fjorårets oppgave fra Skatteetaten eller XML\/ZIP for full aksjeeierbok, eller forhåndsutfyll aksjeklassen fra Brønnøysund\.$/,
    replace:
      "Incorporated before $1. Fetch last year's return from Skatteetaten or import XML/ZIP for the full shareholder register, or pre-fill the share class from Brønnøysund.",
  },
  {
    pattern:
      /^Stiftet før (\d{4})\. Hent fjorårets oppgave fra Skatteetaten eller importer XML\/ZIP for full aksjeeierbok\.$/,
    replace:
      "Incorporated before $1. Fetch last year's return from Skatteetaten or import XML/ZIP for the full shareholder register.",
  },
  {
    pattern:
      /^Aksjonærregisteroppgaven for (\d{4}) er bekreftet mottatt av Skatteetaten \(referanse (.+)\)\.$/,
    replace:
      'The shareholder register return for $1 has been confirmed received by Skatteetaten (reference $2).',
  },
  {
    pattern:
      /^Aksjonærregisteroppgaven for (\d{4}) er bekreftet mottatt av Skatteetaten\.$/,
    replace:
      'The shareholder register return for $1 has been confirmed received by Skatteetaten.',
  },
  {
    pattern:
      /^Slette aksjeklassen «(.+)»\? Tilhørende beholdninger og hendelser i klassen kan bli påvirket\.$/,
    replace:
      'Delete share class "$1"? Associated holdings and events in this class may be affected.',
  },
  {
    pattern: /^Slette aksjonæren «(.+)» fra aksjeeierboken\?$/,
    replace: 'Delete shareholder "$1" from the shareholder register?',
  },
  {
    pattern: /^Slette hendelsen «(.+)» \((\d{4}-\d{2}-\d{2}), klasse (.+)\)\?$/,
    replace: 'Delete event "$1" ($2, class $3)?',
  },
  {
    pattern:
      /^Jeg bekrefter at aksjonærregisteroppgaven \(RF-1086\) for (.+) \(org\.nr\. (.+)\) for inntektsåret (\d{4}) \((.+), hovedskjema og (\d+) underskjema(?:er)?\) er kontrollert og skal sendes til Skatteetaten\.$/,
    replace: (_m, name, orgnr, yr, cls, count) =>
      `I confirm that the shareholder register return (RF-1086) for ${name} (org. no. ${orgnr}) for income year ${yr} (${cls}, main form and ${count} ${
        count === '1' ? 'sub-form' : 'sub-forms'
      }) has been reviewed and should be submitted to Skatteetaten.`,
  },

  // --- /aarsregnskap/ ---
  {
    pattern: /^Kontomapping til Brønnøysund-linjer \(RR-0002-U\) \((\d+) tilpasset\)$/,
    replace: 'Account mapping to Brønnøysund lines (RR-0002-U) ($1 customised)',
  },
  {
    pattern:
      /^Periode (.+?) til (.+?) \((avsluttet regnskapsår|åpent regnskapsår)\)\.$/,
    replace: (_m, from, to, state) =>
      `Period ${translateDateSegment(from)} to ${translateDateSegment(to)} (${
        state === 'avsluttet regnskapsår' ? 'closed financial year' : 'open financial year'
      }).`,
  },
  {
    pattern: /^Årsregnskap (\d{4}) \(#(\d+)\)$/,
    replace: 'Annual accounts $1 (#$2)',
  },
  {
    pattern: /^Altinn-instans: (.+)$/,
    replace: 'Altinn instance: $1',
  },
  {
    pattern: /^Metode: (Altinn-systembruker|ID-porten)$/,
    replace: (_m, method) =>
      `Method: ${method === 'Altinn-systembruker' ? 'Altinn system user' : 'ID-porten'}`,
  },
  {
    pattern: /^Årsresultat: (.+) kr$/,
    replace: 'Net profit: NOK $1',
  },
  {
    pattern:
      /^Årsregnskapet er klargjort i Altinn \((.*)\)\. Signer med ID-porten under Innsendinger for å sende inn\.$/,
    replace:
      'The annual accounts are prepared in Altinn ($1). Sign with ID-porten under Submissions to file.',
  },
  {
    pattern:
      /^Varige driftsmidler balanseført 31\.12: (.+?) kr \(årets avskrivning (.+?) kr\)\. Immaterielle eiendeler 31\.12: (.+?) kr\.$/,
    replace:
      'Property, plant & equipment carried at 31 Dec: NOK $1 (depreciation for the year: NOK $2). Intangible assets at 31 Dec: NOK $3.',
  },
  {
    pattern:
      /^Varige driftsmidler balanseført 31\.12: (.+) kr \(årets avskrivning (.+) kr\)\.$/,
    replace:
      'Property, plant & equipment carried at 31 Dec: NOK $1 (depreciation for the year: NOK $2).',
  },
  {
    pattern: /^Immaterielle eiendeler 31\.12: (.+) kr\.$/,
    replace: 'Intangible assets at 31 Dec: NOK $1.',
  },
  {
    pattern:
      /^Egenkapital: IB (.+) kr, årsresultat (.+) kr, utbytte (.+) kr, UB (.+) kr\.$/,
    replace:
      'Equity: opening NOK $1, net profit NOK $2, dividend NOK $3, closing NOK $4.',
  },
  {
    pattern:
      /^Fra regnskapet: Lønn (.+) kr, arbeidsgiveravgift (.+) kr, pensjon (.+) kr, andre ytelser (.+) kr \(sum (.+) kr\)\.$/,
    replace:
      'From the books: salaries NOK $1, employer NIC NOK $2, pension NOK $3, other benefits NOK $4 (total NOK $5).',
  },
  {
    pattern: /^Ugyldig heltall for linjen «(.+)»: (.+)$/,
    replace: 'Invalid whole number for line "$1": $2',
  },

  // --- /frister/ & /meldinger/ ---
  {
    pattern: /^om (\d+) dager$/,
    replace: 'in $1 days',
  },
  {
    pattern: /^(\d+) dager siden$/,
    replace: '$1 days ago',
  },
  {
    pattern: /^Opprinnelig (.+)$/,
    replace: (_m, d) => `Original ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Aktivert (.+)$/,
    replace: 'Enabled $1',
  },
  {
    pattern: /^sist rotert (.+)$/,
    replace: 'last rotated $1',
  },
  {
    pattern:
      /^Myntos viser foreløpig bare mva-fristene for organisasjonsformen «(.+)»\. Skattemeldingen og de andre årlige fristene står ikke her ennå\.$/,
    replace:
      'Myntos currently only shows VAT deadlines for organisation type "$1". The tax return and other annual deadlines are not listed here yet.',
  },
  {
    pattern:
      /^Regnskapet slutter (.+?)\. Skattemeldingen for det siste året sendes før selskapet slettes, uten en fast dato, og står derfor ikke i listen\. Den sendes under$/,
    replace: (_m, d) =>
      `The accounts end on ${translateDateSegment(d)}. The tax return for the final year is submitted before the company is struck off, with no fixed deadline, and is therefore not in this list. It is submitted under`,
  },
  {
    pattern:
      /^Om årsregnskapet er mottatt, ser Myntos i Enhetsregisteret, sist (.+?)\.$/,
    replace: (_m, d) =>
      `Myntos checks Enhetsregisteret for whether the annual accounts have been received, last checked ${translateDateSegment(d)}.`,
  },
  {
    pattern: /^Viser (\d+) meldinger \((\d+) uleste\)\.$/,
    replace: 'Showing $1 messages ($2 unread).',
  },
  {
    pattern: /^Viser (\d+) meldinger\.$/,
    replace: 'Showing $1 messages.',
  },
  {
    pattern: /^Herav (.+) forfalt$/,
    replace: 'Of which $1 overdue',
  },
  {
    pattern: /^(.+?) · Frist (.+)$/,
    replace: (_m, head, d) => `${translateDateSegment(head)} · Due ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Frist (.+)$/,
    replace: (_m, d) => `Due ${translateDateSegment(d)}`,
  },
  {
    pattern: /^(\d+) (?:dag|dager) igjen av kreditorvarselet$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'day' : 'days'} left of the creditor notice period`,
  },
  {
    pattern: /^Passert for (\d+) (?:dag|dager) siden$/,
    replace: (_m, n) => `Passed ${n} ${n === '1' ? 'day' : 'days'} ago`,
  },
  {
    pattern: /^Renter (.+)$/,
    replace: (_m, rest: string) =>
      `Interest ${rest.replace(/ · Gebyr /g, ' · Fee ')}`,
  },
  {
    pattern: /^Gebyr (.+)$/,
    replace: 'Fee $1',
  },
  {
    pattern: /^Konto (.+)$/,
    replace: 'Account $1',
  },
  {
    pattern: /^Periode (.+)$/,
    replace: (_m, rest: string) =>
      `Period ${rest.replace(/ · Renter /g, ' · Interest ').replace(/ · Gebyr /g, ' · Fee ')}`,
  },

  // --- /buskap/ & /private-uttak/ ---
  {
    pattern: /^Telling 31\. desember (\d{4})$/,
    replace: 'Count 31 December $1',
  },
  {
    pattern: /^Rettet telling 31\. desember (\d{4})$/,
    replace: 'Corrected count 31 December $1',
  },
  {
    pattern: /^Uttak i (\d{4})$/,
    replace: 'Withdrawals in $1',
  },
  {
    pattern: /^Rettede uttak (\d{4})$/,
    replace: 'Corrected withdrawals $1',
  },
  {
    pattern: /^Tellingen er ført som bilag (.+)\.$/,
    replace: 'The count has been posted as voucher $1.',
  },
  {
    pattern: /^Uttakene er ført som bilag (.+)\.$/,
    replace: 'The withdrawals have been posted as voucher $1.',
  },
  {
    pattern:
      /^Skattekortet for (\d{4}) er lagret og inngår i skattemeldingen\.$/,
    replace:
      'The farm tax schedule for $1 has been saved and will be included in the tax return.',
  },
  {
    pattern: /^Satsene er fra (.+)\.$/,
    replace: 'Rates are from $1.',
  },
  {
    pattern: /^Normene er fra (.+)\.$/,
    replace: 'Standard rates are from $1.',
  },
  {
    pattern:
      /^Skattedirektoratet har ikke publisert takseringsreglene for (\d{4}) ennå \(de kommer i desember\)\. Kategoriene er fra (\d{4})\. Linjer med gjennomsnitt og kostpris kan kontrolleres nå; normalverdiene kommer med reglene\.$/,
    replace:
      'The Directorate of Taxes has not yet published the valuation rules for $1 (they are released in December). Categories are from $2. Lines using average and cost price can be verified now; standard values arrive with the rules.',
  },
  {
    pattern:
      /^Skattedirektoratet har ikke publisert takseringsreglene for (\d{4}) ennå \(de kommer i desember\)\.$/,
    replace:
      'The Directorate of Taxes has not yet published the valuation rules for $1 (they are released in December).',
  },
  {
    pattern:
      /^Skattedirektoratet har ikke publisert normene for (\d{4}) ennå \(de kommer i desember\)\. Produkter uten norm, som kjøtt og egg, kan føres nå\.$/,
    replace:
      'The Directorate of Taxes has not yet published the standard rates for $1 (they are released in December). Products without a standard rate, such as meat and eggs, can be recorded now.',
  },
  {
    pattern:
      /^Skattedirektoratet har ikke publisert normene for (\d{4}) ennå \(de kommer i desember\)\.$/,
    replace:
      'The Directorate of Taxes has not yet published the standard rates for $1 (they are released in December).',
  },
  {
    pattern:
      /^Inngående er tellingen for (\d{4}), uendret\. Er den feil, retter du tellingen for (\d{4})\.$/,
    replace:
      'Opening balances are taken unchanged from the $1 count. If they are incorrect, correct the $1 count.',
  },
  {
    pattern: /^Antallet på linje (\d+) kan ikke leses\.$/,
    replace: 'The quantity on line $1 cannot be read.',
  },
  {
    pattern: /^Mengden på linje (\d+) kan ikke leses\.$/,
    replace: 'The quantity on line $1 cannot be read.',
  },
  {
    pattern: /^Verdien på linje (\d+) kan ikke leses\.$/,
    replace: 'The value on line $1 cannot be read.',
  },
  {
    pattern: /^Ugyldig beløp i feltet «(.+)»\.$/,
    replace: 'Invalid amount in field "$1".',
  },
  {
    pattern: /^Innehavers andel \((.+) %\)$/,
    replace: 'Owner share ($1%)',
  },
  {
    pattern: /^Ektefelles andel \((.+) %\)$/,
    replace: 'Spouse share ($1%)',
  },
  {
    pattern:
      /^Lovfestet sats for (\d{4}): minst (.+?) % ved positivt grunnlag \(tillatt (.+?)–(.+?) %\)\. Regnskapsresultat: (.+)\.$/,
    replace: (_m, yr, minR, lo, hi, res) =>
      `Statutory rate for ${yr}: at least ${minR.replace(',', '.')}% on positive basis (permitted ${lo.replace(',', '.')}–${hi.replace(',', '.')}%). Accounting profit: ${res}.`,
  },
  {
    pattern:
      /^Tillatt sats ved dette grunnlaget: (.+?)–(.+?) % \(minst 20 % ved grunnlag fra 30 000 kr; 100 % hvis positivt grunnlag er under 30 000 kr\)\.$/,
    replace: (_m, lo, hi) =>
      `Permitted rate for this basis: ${lo.replace(',', '.')}–${hi.replace(',', '.')}% (at least 20% for a basis from NOK 30,000; 100% if a positive basis is under NOK 30,000).`,
  },
  {
    pattern:
      /^(.+?): bunnfradrag (.+?) \+ (.+?) % av overskytende, maksimalt (.+?)\. Beregnet grunnlag fra regnskapet: (.+)\.$/,
    replace: (_m, src, base, pct, maxD, basis) =>
      `${src}: basic allowance ${base} + ${pct.replace(',', '.')}% of excess, maximum ${maxD}. Calculated basis from the accounts: ${basis}.`,
  },
  {
    pattern: /^Tillatt sats ved dette grunnlaget: (.+)–(.+) %$/,
    replace: 'Permitted rate for this basis: $1–$2%',
  },
  {
    pattern:
      /^(.+?): (Trukket tilbake|Rettet telling|Telling|Rettet liste|Uttak)(?:, bilag ([^,]+))?(?:, (.+))?$/,
    replace: (_m, dt, what, vno, total) => {
      const whatMap: Record<string, string> = {
        'Trukket tilbake': 'Withdrawn',
        'Rettet telling': 'Corrected count',
        Telling: 'Count',
        'Rettet liste': 'Corrected list',
        Uttak: 'Withdrawals',
      };
      return `${translateDateSegment(dt)}: ${whatMap[what] ?? what}${vno ? `, voucher ${vno}` : ''}${total ? `, ${total}` : ''}`;
    },
  },
  {
    pattern: /^bilag (.+?), (.+)$/,
    replace: (_m, vno, d) => `voucher ${vno}, ${translateDateSegment(d)}`,
  },
  {
    pattern: /^uten bilag, (.+)$/,
    replace: (_m, d) => `no voucher, ${translateDateSegment(d)}`,
  },
  {
    pattern: /^Last ned dump for (\d{4}) \(ZIP\)$/,
    replace: 'Download dump for $1 (ZIP)',
  },
  // --- /aksjonaer/, /arsavslutning/, /buskap/, /private-uttak/, /skattemelding/ dynamic patterns ---
  {
    pattern: /^(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2}) · (.+?) \(klasse (.+)\)$/,
    replace: (_m, dt: string, ev: string, cls: string) =>
      `${dt} · ${EXACT[ev] ?? ev} (class ${cls})`,
  },
  {
    pattern:
      /^Importerte (\d+) aksjeklasse\(r\) og (\d+) aksjonær\(er\) fra RF-1086 XML\.$/,
    replace:
      'Imported $1 share class(es) and $2 shareholder(s) from RF-1086 XML.',
  },
  {
    pattern:
      /^Regnskapsåret (\d{4}) er avsluttet(?: med bilag (.+?))?\. Det var selskapets siste regnskapsår; skattemeldingen sender du under Skattemelding\.$/,
    replace: (_m, yr: string, vno?: string) =>
      `Financial year ${yr} has been closed${vno ? ` with voucher ${vno}` : ''}. That was the company's final financial year; submit the tax return under Tax return.`,
  },
  {
    pattern: /^(.+?): (.+?) 1\. januar, (.+?) 31\. desember$/,
    replace: (_m, kind: string, open: string, close: string) =>
      `${EXACT[kind] ?? kind}: ${open} on 1 January, ${close} on 31 December`,
  },
  {
    pattern:
      /^Dette erstatter den førte tellingen\. Bilaget reverseres, og dette føres per (.+)\.$/,
    replace:
      'This replaces the posted count. The voucher will be reversed and this will be posted as of $1.',
  },
  {
    pattern: /^Dette føres som ett bilag per (.+) i journalen for telling\.$/,
    replace: 'This will be posted as one voucher as of $1 in the count journal.',
  },
  {
    pattern: /^(.+?), kode (\S+)$/,
    replace: (_m, reason: string, code: string) =>
      `${EXACT[reason] ?? reason}, code ${code}`,
  },
  {
    pattern:
      /^Dette erstatter de førte uttakene\. Bilaget reverseres, og dette føres (.+?) mot privatkontoen 2060\.$/,
    replace:
      'This replaces the posted withdrawals. The voucher will be reversed and this will be posted on $1 against private account 2060.',
  },
  {
    pattern: /^Dette føres som ett bilag (.+?) mot privatkontoen 2060\.$/,
    replace:
      'This will be posted as one voucher on $1 against private account 2060.',
  },
  {
    pattern: /^Fjorårsverdier importert\. (.+)$/,
    replace: 'Prior-year values imported. $1',
  },
  {
    pattern: /^Henter fjorårets skattemelding \((\d{4})\) fra Skatteetaten …$/,
    replace: "Fetching last year's tax return ($1) from Skatteetaten …",
  },
  {
    pattern: /^Hentet fjorårets verdier fra Skatteetaten\. (.+)$/,
    replace: "Fetched prior-year values from Skatteetaten. $1",
  },
];

const EXACT: Record<string, string> = {
  // =========================================================================
  // /aarsregnskap/: Annual accounts (RR-0002)
  // =========================================================================
  'Årsregnskap til Regnskapsregisteret (RR-0002)':
    'Annual accounts to the Register of Company Accounts (RR-0002)',
  'Utarbeid årsregnskap med noter og protokoller, og send RR-0002 til Regnskapsregisteret via Altinn 3.':
    'Prepare annual accounts with notes and minutes, and submit RR-0002 to Regnskapsregisteret via Altinn 3.',
  'Frist og innsending': 'Deadline and submission',
  'Alle aksjeselskaper skal sende årsregnskapet til Brønnøysund innen en måned etter fastsettelse i generalforsamlingen og senest 31. juli. Du kan klargjøre innsendingen med Altinn-systembruker eller ID-porten, og signere og sende inn med ID-porten.':
    'All limited companies (AS) must submit their annual accounts to Brønnøysundregistrene within one month after adoption by the general meeting and no later than 31 July. You can prepare the filing with an Altinn system user or ID-porten, and sign and submit using ID-porten.',
  'Henter årsregnskapet …': 'Loading annual accounts …',
  'Du har ulagrede endringer. Lagre før du laster ned PDF eller sender til Altinn':
    'You have unsaved changes. Save before downloading a PDF or submitting to Altinn',
  'Seksjoner i årsregnskapet': 'Sections of the annual accounts',
  'Oversikt og dokumenter': 'Overview & documents',
  'Selskap og styre': 'Company & board',
  Noter: 'Notes',
  'Innsending (Altinn 3)': 'Submission (Altinn 3)',
  'Årsregnskap (PDF)': 'Annual accounts (PDF)',
  'Styreprotokoll (PDF)': 'Board minutes (PDF)',
  'Generalforsamling (PDF)': 'General meeting minutes (PDF)',
  'Hovedskjema (XML)': 'Main form (XML)',
  'Selskapsregnskap (XML)': 'Company accounts (XML)',
  'Sum driftsinntekter': 'Total operating revenue',
  'Sum gjeld': 'Total liabilities',
  'Resultatregnskap og balanse': 'Income statement and balance sheet',
  'Tall i hele norske kroner (RR-0002-U). Fjorårstall hentes automatisk hvis forrige år er ført i Myntos, eller kan fylles inn manuelt.':
    'Figures in whole NOK (RR-0002-U). Prior-year figures are fetched automatically if the previous year was recorded in Myntos, or can be entered manually.',
  'Rediger sammenligningstall (fjoråret)': 'Edit comparative figures (prior year)',
  Note: 'Note no.',
  'Overføringer og disponeringer': 'Transfers and allocations',
  'Balanse: Eiendeler': 'Balance sheet: Assets',
  'Balanse: Egenkapital og gjeld': 'Balance sheet: Equity and liabilities',
  'Lagre sammenligningstall': 'Save comparative figures',
  'Skriv hele kroner uten desimaler. La stå tomt for å fjerne overstyring.':
    'Enter whole NOK without decimals. Leave blank to remove an override.',
  'Fastsettelse, revisjon og protokoller': 'Adoption, audit, and minutes',
  'Opplysningene sendes i hovedskjemaet (RR-0002) og brukes til å fylle ut styre- og generalforsamlingsprotokollene.':
    'These details are submitted in the main form (RR-0002) and used to populate the board and general meeting minutes.',
  'Fastsettelsesdato (generalforsamling)': 'Adoption date (general meeting)',
  'Bekreftende representant (fullt navn)': 'Confirming representative (full name)',
  'E-post for vedtak fra Brønnøysund (valgfritt)':
    'Email for notices from Brønnøysundregistrene (optional)',
  'Foreslått ordinært utbytte (kr)': 'Proposed ordinary dividend (NOK)',
  'Regnskapsreglene for små foretak følges (regnskapsloven § 1-6)':
    'Accounting rules for small enterprises are followed (Accounting Act § 1-6)',
  'Selskapet har besluttet fravalg av revisjon (aksjeloven § 7-6)':
    'The company has opted out of statutory audit (Limited Liability Companies Act § 7-6)',
  'Årsregnskapet er utarbeidet av ekstern autorisert regnskapsfører':
    'The annual accounts were prepared by an external authorised accountant',
  'Ekstern autorisert regnskapsfører har bistått i løpende bokføring':
    'An external authorised accountant assisted with ongoing bookkeeping',
  'Selskapet er morselskap i et konsern': 'The company is a parent company in a group',
  'Dette er et avviklingsregnskap': 'These are liquidation accounts',
  'Opplysninger til styre- og generalforsamlingsprotokoll':
    'Details for board and general meeting minutes',
  'Dato for styremøte': 'Board meeting date',
  'Sted for styremøte': 'Board meeting location',
  'Dato for generalforsamling': 'General meeting date',
  'Sted for generalforsamling': 'General meeting location',
  'Møteleder i generalforsamlingen': 'Chair of the general meeting',
  'Medundertegner til protokollen': 'Co-signatory for the minutes',
  'Styremedlemmer (en person per linje: Navn, Rolle)':
    'Board members (one person per line: Name, Role)',
  'Noter til årsregnskapet (små foretak)':
    'Notes to the annual accounts (small enterprises)',
  'Lovpålagte noteopplysninger etter regnskapsloven kapittel 7. Tall fra regnskapet, aksjeeierboken og anleggsregisteret fylles ut automatisk.':
    'Statutory note disclosures under Chapter 7 of the Accounting Act. Figures from the ledger, shareholder register, and fixed asset register are filled in automatically.',
  'Note 1: Regnskapsprinsipper og fortsatt drift':
    'Note 1: Accounting principles and going concern',
  Regnskapsprinsipper: 'Accounting principles',
  'Det foreligger vesentlig usikkerhet om fortsatt drift':
    'There is material uncertainty regarding going concern',
  'Redegjørelse for usikkerhet om fortsatt drift (påkrevd ved avkryssing)':
    'Statement on going concern uncertainty (required when checked)',
  'Note 2: Antall årsverk, lønnskostnader og pensjon (OTP)':
    'Note 2: Full-time equivalents, payroll costs, and pension (OTP)',
  'Antall årsverk i regnskapsåret (påkrevd av Brønnøysund, bruk 0 hvis ingen)':
    'Number of FTEs during the financial year (required by Brønnøysundregistrene, enter 0 if none)',
  'Selskapet er pliktig til å ha obligatorisk tjenestepensjon (OTP)':
    'The company is required to have a mandatory occupational pension (OTP)',
  'Tekst til lønns- og pensjonsnoten': 'Text for payroll and pension note',
  'Note 3: Aksjekapital og aksjonærer': 'Note 3: Share capital and shareholders',
  'Aksjekapital og aksjonæroversikt (utfylt fra aksjeeierboken)':
    'Share capital and shareholder overview (populated from the shareholder register)',
  'Note 4: Varige driftsmidler og immaterielle eiendeler':
    'Note 4: Property, plant & equipment and intangible assets',
  'Tilleggstekst om anleggsmidler og avskrivninger':
    'Additional note on fixed assets and depreciation',
  'Note 5 og 6: Skatt og egenkapital': 'Notes 5 & 6: Tax and equity',
  Skattenote: 'Tax note',
  'Note 7: Bundne bankinnskudd, gjeld, pantstillelser og lån til nærstående':
    'Note 7: Restricted bank deposits, liabilities, pledges, and related-party loans',
  'Bundne skattetrekksmidler (kr)': 'Restricted payroll tax withholding funds (NOK)',
  'Gjeld som forfaller etter 5 år (kr)': 'Liabilities falling due after 5 years (NOK)',
  'Gjeld sikret ved pant (kr)': 'Liabilities secured by pledge (NOK)',
  'Balanseført verdi av pantsatte eiendeler (kr)':
    'Carrying value of pledged assets (NOK)',
  'Garantiforpliktelser utenom balansen (kr)':
    'Off-balance-sheet guarantee commitments (NOK)',
  'Lån til styremedlemmer (kr)': 'Loans to board members (NOK)',
  'Lån til daglig leder / ledende personer (kr)':
    'Loans to managing director / key executives (NOK)',
  'Mer om gjeld, pantstillelser og bundne midler':
    'More about liabilities, pledges, and restricted funds',
  'Mer om lån eller sikkerhetsstillelse til nærstående':
    'More about loans or collateral to related parties',
  'Egendefinerte noter og ytterligere opplysninger':
    'Custom notes and additional disclosures',
  'Legg til egen note': 'Add custom note',
  'Ytterligere opplysninger (f.eks. hendelser etter balansedagen)':
    'Additional disclosures (e.g. subsequent events after the balance sheet date)',
  'Lagre utkast og noter': 'Save draft and notes',
  'Lagrer opplysninger fra både «Selskap og styre» og «Noter».':
    'Saves details from both "Company & board" and "Notes".',
  'Send til Regnskapsregisteret (Altinn 3)':
    'Submit to Regnskapsregisteret (Altinn 3)',
  'Viktig om personvern: Årsregnskapet og eventuelle PDF-vedlegg blir offentlige i Regnskapsregisteret. Ikke legg inn fødselsnummer eller andre sensitive personopplysninger i notene.':
    'Important privacy notice: The annual accounts and any PDF attachments become public in Regnskapsregisteret. Do not include national ID numbers or other sensitive personal data in the notes.',
  'Legg ved komplett årsregnskap med noter som PDF-vedlegg i Altinn':
    'Attach complete annual accounts with notes as a PDF attachment in Altinn',
  'Jeg bekrefter at resultatregnskap, balanse og noter er kontrollert og i samsvar med generalforsamlingens vedtak.':
    'I confirm that the income statement, balance sheet, and notes have been reviewed and match the resolution of the general meeting.',
  'Klargjør og lås i Altinn (systembruker)':
    'Prepare and lock in Altinn (system user)',
  'Klargjør i Altinn (ID-porten)': 'Prepare in Altinn (ID-porten)',
  'Send og signer med ID-porten': 'Submit and sign with ID-porten',
  'Innsendinger og arkiv': 'Submissions and archive',
  'Alle klargjorte og signerte årsregnskaper arkiveres med XML, vedlegg og kvittering fra Altinn.':
    'All prepared and signed annual accounts are archived with XML, attachments, and receipts from Altinn.',
  'Ingen innsendinger for dette regnskapsåret ennå.':
    'No submissions for this financial year yet.',

  // Dynamic strings for /aarsregnskap/
  'Avslutt redigering av fjorårstall': 'Finish editing prior-year figures',
  'Du har ulagrede endringer i utkastet og notene som ikke blir med til Altinn før du lagrer. Vil du fortsette uten å lagre først?':
    'You have unsaved changes in the draft and notes that will not be included in Altinn until you save. Continue without saving first?',
  'Du har ulagrede endringer i utkastet. Bytte regnskapsår uten å lagre?':
    'You have unsaved changes in the draft. Switch financial year without saving?',
  'Du har ulagrede endringer som ikke vil vises i dokumentet før du lagrer. Vil du laste ned likevel?':
    'You have unsaved changes that will not appear in the document until you save. Download anyway?',
  'Henter status fra Altinn …': 'Fetching status from Altinn …',
  'Klargjør og låser årsregnskapet i Altinn med systembruker …':
    'Preparing and locking annual accounts in Altinn with system user …',
  'Klargjør årsregnskapet i Altinn med ID-porten …':
    'Preparing annual accounts in Altinn with ID-porten …',
  'Klargjøring i Altinn feilet.': 'Preparation in Altinn failed.',
  'Klarte ikke å hente status.': 'Could not fetch status.',
  'Klarte ikke å hente året.': 'Could not load the year.',
  'Klarte ikke å hente årsregnskapet.': 'Could not load the annual accounts.',
  'Klarte ikke å lagre sammenligningstall.': 'Could not save comparative figures.',
  'Klarte ikke å lagre utkastet.': 'Could not save the draft.',
  'Lagrer sammenligningstall …': 'Saving comparative figures …',
  'Lagrer utkast og noter …': 'Saving draft and notes …',
  'Regnskapet er endret siden klargjøring':
    'The books have changed since preparation',
  'Sender og signerer årsregnskapet til Regnskapsregisteret med ID-porten …':
    'Submitting and signing annual accounts to Regnskapsregisteret with ID-porten …',
  'Signerer og sender årsregnskapet til Regnskapsregisteret …':
    'Signing and submitting annual accounts to Regnskapsregisteret …',
  'Utkast og noter er lagret.': 'Draft and notes saved.',
  'avsluttet regnskapsår': 'closed financial year',
  'åpent regnskapsår': 'open financial year',
  'Åpne i Altinn ↗': 'Open in Altinn ↗',
  'Årsregnskapet er klargjort og låst i Altinn, klart for signering.':
    'The annual accounts are prepared and locked in Altinn, ready for signing.',
  'Årsregnskapet er signert og sendt inn til Regnskapsregisteret.':
    'The annual accounts have been signed and submitted to Regnskapsregisteret.',
  'Hent status og kvittering': 'Fetch status and receipt',
  'Innsending til Altinn feilet.': 'Submission to Altinn failed.',
  'Sammenligningstall lagret.': 'Comparative figures saved.',
  'Signer og send inn med ID-porten': 'Sign and submit with ID-porten',
  'Signeringen i Altinn feilet.': 'Signing in Altinn failed.',
  'Status oppdatert fra Altinn.': 'Status updated from Altinn.',
  'Klargjort i Altinn (ikke låst)': 'Prepared in Altinn (not locked)',
  'Låst i Altinn, klar for signering': 'Locked in Altinn, ready for signing',
  'Signert og sendt til Regnskapsregisteret':
    'Signed and submitted to Regnskapsregisteret',
  'Mottatt med kvittering': 'Received with receipt',
  'Vedlagt årsregnskap (PDF)': 'Attached annual accounts (PDF)',
  'Kvittering fra Altinn (PDF)': 'Receipt from Altinn (PDF)',
  'Signaturbevis (JSON)': 'Signature proof (JSON)',
  'Innsending til Brønnøysundregistrene er ikke satt opp i denne installasjonen ennå. Du kan fortsatt laste ned XML og PDF.':
    'Submission to Brønnøysundregistrene is not configured in this installation yet. You can still download XML and PDF.',
  'Rett feilene øverst på siden før årsregnskapet kan sendes til Altinn.':
    'Fix the errors at the top of the page before submitting the annual accounts to Altinn.',
  'Altinn-systembruker og ID-porten er klare. Du kan klargjøre med systembruker eller sende og signere direkte med ID-porten.':
    'Altinn system user and ID-porten are ready. You can prepare with the system user or submit and sign directly with ID-porten.',
  'Altinn-systembruker er godkjent for klargjøring. Selve signeringen krever ID-porten fra styremedlem eller daglig leder.':
    'Altinn system user is approved for preparation. Signing itself requires ID-porten from a board member or managing director.',
  'Du er logget inn med ID-porten og kan både klargjøre og signere årsregnskapet direkte i Altinn.':
    'You are signed in with ID-porten and can both prepare and sign the annual accounts directly in Altinn.',
  'Du kan sende og signere årsregnskapet direkte med ID-porten (innlogging skjer automatisk underveis), eller koble til Altinn-systembruker under Innstillinger for å klargjøre først.':
    'You can submit and sign the annual accounts directly with ID-porten (sign-in happens automatically along the way), or connect an Altinn system user under Settings to prepare first.',
  'Logg inn med ID-porten for å sende og signere årsregnskapet, eller koble til Altinn-systembruker under Innstillinger for å klargjøre først.':
    'Sign in with ID-porten to submit and sign the annual accounts, or connect an Altinn system user under Settings to prepare first.',
  'Verken Altinn-systembruker eller ID-porten er tilgjengelig i denne installasjonen.':
    'Neither Altinn system user nor ID-porten is available in this installation.',
  'Er du ikke logget inn med ID-porten ennå, går knappen innom ID-porten først og fullfører automatisk når du er tilbake.':
    'If you are not signed in with ID-porten yet, the button takes you through ID-porten first and completes automatically once you return.',
  'Henter status og kvittering fra Altinn …': 'Fetching status and receipt from Altinn …',
  'Kvittering fra Altinn er mottatt og lagret.': 'Receipt from Altinn has been received and saved.',
  'Kvitteringen er ikke klar i Altinn ennå. Bruk «Hent status og kvittering» igjen om litt.':
    'The receipt is not ready in Altinn yet. Click "Fetch status and receipt" again in a moment.',
  'Årsregnskapet er signert, sendt inn, og kvitteringen fra Altinn er lagret.':
    'The annual accounts have been signed and submitted, and the receipt from Altinn has been saved.',
  'Årsregnskapet er signert og sendt inn til Regnskapsregisteret. Kvitteringen hentes automatisk.':
    'The annual accounts have been signed and submitted to Regnskapsregisteret. The receipt is being fetched automatically.',
  'Du er logget inn med ID-porten, men årsregnskapet ble ikke sendt fordi tallene eller utkastet endret seg underveis. Kontroller opplysningene og prøv igjen.':
    'You are signed in with ID-porten, but the annual accounts were not submitted because the figures or draft changed along the way. Please review the details and try again.',
  'Du er logget inn med ID-porten, men innsendingen står ikke lenger klar for signering. Se over listen under.':
    'You are signed in with ID-porten, but the submission is no longer ready for signing. Please review the list below.',

  // =========================================================================
  // /aksjonaer/: Shareholder register return (RF-1086)
  // =========================================================================
  'Aksjonærregisteroppgave (RF-1086)': 'Shareholder register return (RF-1086)',
  'Frist 31. januar': 'Deadline 31 January',
  'Nøkkeltall for aksjeeierboken': 'Key figures for the shareholder register',
  Aksjer: 'Shares',
  Aksjonærer: 'Shareholders',
  'Ingen ennå': 'None yet',
  '1 underskjema': '1 sub-form',
  'Ikke ført ennå': 'Not posted yet',
  'Stemmer med regnskapet': 'Matches the ledger',
  'Avviker fra aksjekapital': 'Differs from share capital',
  'Forslag fra styret i Brønnøysund:': 'Suggestions from the board in Brønnøysund:',
  'Ingen aksjonærer registrert ennå. Velg et forslag over eller klikk «Legg til aksjonær».':
    'No shareholders registered yet. Pick a suggestion above or click "Add shareholder".',
  'Direkte innsending av aksjonærregisteroppgaven er ikke satt opp i denne installasjonen ennå. Du kan likevel laste ned ferdig validert RF-1086 XML under.':
    'Direct submission of the shareholder register return is not configured in this installation yet. You can still download the validated RF-1086 XML below.',
  'For å sende aksjonærregisteroppgaven direkte til Skatteetaten må selskapet ha en godkjent Altinn-systembruker.':
    'To submit the shareholder register return directly to Skatteetaten, the company needs an approved Altinn system user.',
  'Endre kontaktopplysninger': 'Edit contact details',
  'Endre kontaktopplysninger til Skatteetaten': 'Edit contact details for Skatteetaten',
  'Forhåndsvis eller last ned XML (RF-1086)': 'Preview or download XML (RF-1086)',
  'Tidligere innsendinger': 'Previous submissions',
  'Ingen hendelser': 'No events',
  'Forhåndsutfyll utbytte': 'Pre-fill dividend',
  'Vanlige hendelser': 'Common events',
  'Utbytte / aksjonærlån': 'Dividend / shareholder loan',
  'Kapitalendringer og omorganisering': 'Capital changes and restructuring',
  'Kapitalforhøyelse – økt pålydende': 'Capital increase – increased par value',
  'Kapitalnedsettelse / tilbakebetaling overkurs':
    'Capital reduction / share premium repayment',
  'Tilbakebetaling av innbetalt kapital': 'Repayment of paid-in capital',
  'Skattefri utfisjonering – redusert pålydende': 'Tax-free demerger – reduced par value',
  'Skattefri fisjon – overtakende selskap': 'Tax-free demerger – acquiring company',
  'Skattefri fusjon – overtakende selskap': 'Tax-free merger – acquiring company',
  'Skattefri fusjon / trekantfusjon – avgang': 'Tax-free merger / triangular merger – disposal',
  'Sammenslåing, deling eller korrigering av aksjeklasse':
    'Share class merge, split, or correction',
  'Likvidasjon / partiell likvidasjon / sletting':
    'Liquidation / partial liquidation / cancellation',
  'Valgfrie felter (beskrivelse, overkurs, klokkeslett)':
    'Optional fields (description, share premium, time of day)',
  'Oppgi overdragende eller overtakende selskap slik Skatteetaten krever. Ved trekantfusjon eller trekantfisjon fyller du inn både overtakende selskaps org.nr. og overtakende morselskap under, og setter vederlagsaksjene kun på morselskapet.':
    'Enter the transferring or acquiring company as required by Skatteetaten. For a triangular merger or demerger, enter both the acquiring company org. no. and the acquiring parent company below, and put consideration shares only on the parent company.',
  'Vis kildeskatt': 'Show withholding tax',
  'Fordel likt': 'Split evenly',
  'Fordel etter eierandel': 'Split by ownership',
  'Aksjeklasser og inngående kapital': 'Share classes and opening capital',
  'Innbetalt aksjekapital, overkurs og ISIN (valgfritt)':
    'Paid-in share capital, share premium, and ISIN (optional)',
  'For et nystiftet selskap lar du inngående verdier stå på 0 og registrerer stiftelsen under Hendelser i året.':
    'For a newly incorporated company, leave opening values at 0 and record the incorporation under Corporate events during the year.',
  'Hent eller importer opplysninger': 'Fetch or import details',
  'Koble til Altinn →': 'Connect Altinn →',
  'Ingen aksjeklasse': 'No share class',
  'Brønnøysund · Skatteetaten · XML/ZIP': 'Brønnøysund · Skatteetaten · XML/ZIP',
  Innsendt: 'Submitted',
  'Klar til innsending': 'Ready to submit',
  'Mangler opplysninger': 'Missing details',
  'Trenger Altinn': 'Needs Altinn',
  'Henter opplysninger fra Brønnøysund …': 'Fetching details from Brønnøysund …',
  'Hentet fra Brønnøysund og opprettet 01 Ordinære aksjer.':
    'Fetched from Brønnøysund and created 01 Ordinary shares.',
  'Opprettet 01 Ordinære aksjer fra Brønnøysund.':
    'Created 01 Ordinary shares from Brønnøysund.',
  'Slår opp i Brønnøysund …': 'Looking up in Brønnøysund …',
  'Aksjeeierbok og aksjonærregisteroppgave (RF-1086) til Skatteetaten. Frist 31. januar.':
    'Shareholder register and return (RF-1086) to Skatteetaten. Deadline 31 January.',
  'Aksjeeierbok PDF': 'Shareholder register PDF',
  'Henter aksjeeierboken …': 'Loading shareholder register …',
  'Aksjekapital og aksjeklasser': 'Share capital and share classes',
  'Avstemmes mot konto 2000 i regnskapet per 31.12.':
    'Reconciled against ledger account 2000 as of 31.12.',
  'Aksjekapital 01.01': 'Share capital 01.01',
  'Konto 2000 (31.12)': 'Account 2000 (31.12)',
  'Hent fra registre eller fil': 'Fetch from registers or file',
  'Hent fra fjorårets oppgave': "Fetch from last year's return",
  'Hent fra Brønnøysund': 'Fetch from Brønnøysund',
  'Henter fra Brønnøysund …': 'Fetching from Brønnøysund …',
  'Importer XML/ZIP': 'Import XML/ZIP',
  'Importer RF-1086 fra XML eller ZIP': 'Import RF-1086 from XML or ZIP',
  'Last opp fjorårets hovedskjema (RF-1086) og underskjema (RF-1086-U) som enkeltfiler eller ZIP-arkiv.':
    "Upload last year's main form (RF-1086) and sub-forms (RF-1086-U) as individual files or a ZIP archive.",
  'XML- eller ZIP-filer': 'XML or ZIP files',
  'Importer fra fil': 'Import from file',
  Brønnøysundregistrene: 'Brønnøysund Register Centre',
  'Opplysninger fra Brønnøysundregistrene': 'Details from the Brønnøysund Register Centre',
  'Forhåndsutfyll 01 Ordinære aksjer': 'Pre-fill 01 Ordinary shares',
  'Opprett 01 Ordinære aksjer': 'Create 01 Ordinary shares',
  'Koble til Altinn for fjorårets oppgave →': "Connect Altinn for last year's return →",
  'Forhåndsutfyll stiftelse': 'Pre-fill incorporation',
  'Forslag fra styret og ledelsen i Brønnøysund – velg bare faktiske eiere og fyll inn fødselsnummer.':
    'Suggestions from the board and management in Brønnøysund – select only actual owners and enter their national ID.',
  'Aksjeklassen er klar. Legg til eierne under og bruk «Forhåndsutfyll stiftelse» under Hendelser i året.':
    'The share class is ready. Add the owners below and click "Pre-fill incorporation" under Corporate events during the year.',
  'Ingen aksjeklasse registrert ennå. Opprett 01 Ordinære aksjer eller hent fra Brønnøysund.':
    'No share class registered yet. Create 01 Ordinary shares or fetch from Brønnøysund.',
  'Ingen aksjeklasse registrert ennå. Opprett 01 Ordinære aksjer (0 i inngående balanse) og registrer stiftelsen under.':
    'No share class registered yet. Create 01 Ordinary shares (0 opening balance) and record the incorporation below.',
  'Ingen aksjeklasse registrert ennå. Opprett 01 Ordinære aksjer, importer XML/ZIP, eller koble til Altinn.':
    'No share class registered yet. Create 01 Ordinary shares, import XML/ZIP, or connect Altinn.',
  'Ingen aksjeklasse registrert ennå. Opprett 01 Ordinære aksjer eller hent opplysninger over.':
    'No share class registered yet. Create 01 Ordinary shares or fetch details above.',
  'Ny aksjeklasse': 'New share class',
  'Inngående år (tomt for nystiftet)': 'Opening year (blank if newly incorporated)',
  'Inngående balanse per 31.12 (år, tomt for nystiftet)':
    'Opening balance as of 31.12 (year, blank if newly incorporated)',
  'Inngående pålydende (kr)': 'Opening par value (NOK)',
  'Inngående innbetalt AK (kr)': 'Opening paid-in share capital (NOK)',
  'Inngående overkurs (kr)': 'Opening share premium (NOK)',
  'For et nystiftet selskap lar du inngående verdier stå på 0 og registrerer stiftelsen under.':
    'For a newly incorporated company, leave opening values at 0 and record the incorporation below.',
  'Eiere i selskapet. Fødselsnummer vises maskert.':
    'Company owners. National ID numbers are shown masked.',
  'Ingen aksjonærer registrert ennå. Legg til eierne av selskapet over.':
    'No shareholders registered yet. Add the company owners above.',
  'Adresse, landkode, e-post og egne aksjer (valgfritt)':
    'Address, country code, email and treasury shares (optional)',
  'Endringer i aksjekapital, eierskap eller utbytte i inntektsåret.':
    'Changes in share capital, ownership, or dividends during the income year.',
  'Ingen hendelser registrert i dette året. Trengs bare ved stiftelse, endringer eller utbytte.':
    'No events recorded for this year. Only needed for incorporation, changes, or dividends.',
  'Aksjekapital 01.01 (hele selskapet)': 'Share capital 01.01 (entire company)',
  'Aksjekapital 31.12 (hele selskapet)': 'Share capital 31.12 (entire company)',
  'Konto 2000 i regnskapet (31.12)': 'Account 2000 in the ledger (31.12)',
  Klasse: 'Class',
  'Aksjer 01.01 → 31.12': 'Shares 01.01 → 31.12',
  'Pålydende 31.12': 'Par value 31.12',
  'Aksjekapital 31.12': 'Share capital 31.12',
  'Innbetalt AK': 'Paid-in share capital',
  Overkurs: 'Share premium',
  'Ingen aksjeklasse registrert ennå. Legg til 01 Ordinære aksjer, eller hent fra fjorårets oppgave hos Skatteetaten.':
    "No share class registered yet. Add 01 Ordinary shares, or fetch from last year's return at Skatteetaten.",
  Aksjeklassekode: 'Share class code',
  'ISIN (valgfritt)': 'ISIN (optional)',
  'Inngående år (fjoråret, la stå tomt for nystiftet)':
    'Opening year (prior year; leave blank if newly incorporated)',
  'Inngående antall aksjer': 'Opening number of shares',
  'Inngående pålydende per aksje (kr)': 'Opening par value per share (NOK)',
  'Inngående aksjekapital (kr)': 'Opening share capital (NOK)',
  'Inngående innbetalt aksjekapital (kr)': 'Opening paid-in share capital (NOK)',
  'Inngående innbetalt overkurs (kr)': 'Opening paid-in share premium (NOK)',
  'For et nystiftet selskap i året lar du inngående verdier stå på 0 og registrerer stiftelsen som en hendelse under.':
    'For a company incorporated during the year, leave opening values at 0 and record the incorporation as an event below.',
  'Lagre aksjeklasse': 'Save share class',
  Aksjeeierbok: 'Shareholder register',
  'Hver aksjonær med beholdning ved årets start eller slutt, eller med hendelser i året, får sitt eget underskjema (RF-1086-U). Fødselsnummer vises maskert i oversikten.':
    'Every shareholder with a holding at the start or end of the year, or with events during the year, gets their own sub-form (RF-1086-U). National ID numbers are shown masked in the overview.',
  'Legg til aksjonær': 'Add shareholder',
  Aksjonær: 'Shareholder',
  Identifikator: 'Identifier',
  'Ingen aksjonærer registrert ennå. Legg til eierne av selskapet for å bygge aksjeeierboken.':
    'No shareholders registered yet. Add the owners of the company to build the shareholder register.',
  'Ny aksjonær': 'New shareholder',
  'Type aksjonær': 'Shareholder type',
  'Norsk person': 'Norwegian individual',
  'Norsk selskap (AS mv.)': 'Norwegian company (AS, etc.)',
  'Utenlandsk aksjonær': 'Foreign shareholder',
  'Brukes kun i RF-1086-U til Skatteetaten. La feltet stå tomt ved redigering for å beholde lagret nummer.':
    'Used only in RF-1086-U to Skatteetaten. Leave blank when editing to keep the stored number.',
  'Organisasjonsnummer (9 siffer)': 'Organisation number (9 digits)',
  'Utenlandsk ID (UTL + 9 siffer, valgfritt)': 'Foreign ID (UTL + 9 digits, optional)',
  'Landkode (ISO-2)': 'Country code (ISO-2)',
  'Egne aksjer (selskapet eier aksjene selv)':
    'Treasury shares (owned by the company itself)',
  'Lagre aksjonær': 'Save shareholder',
  'Hendelser i året': 'Corporate events during the year',
  'Registrer stiftelse, nyemisjon, kjøp og salg, utbytte, splitt, spleis, fondsemisjon, kapitalendringer eller likvidasjon i inntektsåret.':
    'Record incorporation, share issue, transfers, dividends, stock split, reverse split, bonus issue, capital changes, or liquidation during the income year.',
  'Registrer hendelse': 'Record event',
  'Ingen hendelser registrert i dette inntektsåret. Dersom eierforhold og aksjekapital var uendret gjennom året, trengs ingen hendelser.':
    'No events recorded for this income year. If ownership and share capital remained unchanged throughout the year, no events are needed.',
  'Ny aksjehendelse': 'New share event',
  Aksjeklasse: 'Share class',
  Hendelsestype: 'Event type',
  Stiftelse: 'Incorporation',
  Nyemisjon: 'Share issue',
  'Overdragelse (kjøp/salg/arv/gave)': 'Transfer (purchase/sale/inheritance/gift)',
  Aksjesplitt: 'Stock split',
  Aksjespleis: 'Reverse stock split',
  Fondsemisjon: 'Bonus issue',
  'Kapitalforhøyelse (økt pålydende)': 'Capital increase (increased par value)',
  Kapitalnedsettelse: 'Capital reduction',
  Likvidasjon: 'Liquidation',
  Undertype: 'Subtype',
  'Antall aksjer (samlet)': 'Number of shares (total)',
  'Pålydende etter hendelsen (kr)': 'Par value after event (NOK)',
  'Samlet beløp / aksjekapital (kr)': 'Total amount / share capital (NOK)',
  'Samlet overkurs (kr, valgfritt)': 'Total share premium (NOK, optional)',
  'Beløp per aksje (kr, valgfritt)': 'Amount per share (NOK, optional)',
  'Fordeling på aksjonærer': 'Allocation across shareholders',
  'Lagre hendelse': 'Save event',
  'Kontroll og innsending til Skatteetaten':
    'Validation and submission to Skatteetaten',
  'Det er den som kan føre i regnskapet, som sender inn aksjonærregisteroppgaven.':
    'Anyone with bookkeeping write access can submit the shareholder register return.',
  'Rett feilene som står øverst på siden. Deretter kan aksjonærregisteroppgaven sendes inn.':
    'Fix the errors shown at the top of the page. Once resolved, the shareholder register return can be submitted.',
  'Direkte innsending av aksjonærregisteroppgaven er ikke satt opp i denne installasjonen ennå. Du kan likevel laste ned ferdig validert RF-1086 XML over.':
    'Direct submission of the shareholder register return is not configured in this installation yet. You can still download the validated RF-1086 XML above.',
  'For å sende aksjonærregisteroppgaven direkte til Skatteetaten må selskapet ha en godkjent Altinn-systembruker. Godkjenningen i Altinn bekrefter samtidig selskapet, og under «Avansert» kan du begrense tilgangen til kun RF-1086.':
    'To submit the shareholder register return directly to Skatteetaten, the company needs an approved Altinn system user. Approving it in Altinn also verifies the company, and under "Advanced" you can limit access to RF-1086 only.',
  'Sett opp Altinn-systembruker →': 'Set up Altinn system user →',
  'Aksjeklasse som skal sendes': 'Share class to submit',
  'Kontakt-e-post til Skatteetaten': 'Contact email for Skatteetaten',
  'Kontaktperson (navn)': 'Contact person (name)',
  'Rolle (valgfritt)': 'Role (optional)',
  'Telefon (valgfritt)': 'Phone (optional)',
  'Forhåndsvis eller last ned XML før innsending:':
    'Preview or download XML before submitting:',
  'Last ned hovedskjema (RF-1086 XML)': 'Download main form (RF-1086 XML)',
  'Send inn aksjonærregisteroppgaven': 'Submit shareholder register return',
  'Innsendinger for året': 'Submissions for the year',
  'Må rettes før innsending av RF-1086': 'Must be fixed before submitting RF-1086',
  'Må rettes før innsending av årsregnskapet':
    'Must be fixed before submitting the annual accounts',
  'Må rettes før innsending av skattemeldingen':
    'Must be fixed before submitting the tax return',
  'Merknader til kontroll': 'Notes to review',

  // Dynamic strings for /aksjonaer/
  'Beløp (kr)': 'Amount (NOK)',
  'Henter fjorårets aksjonærregisteroppgave fra Skatteetaten …':
    "Fetching last year's shareholder register return from Skatteetaten …",
  'Ingen føringer på konto 2000 ennå': 'No postings on account 2000 yet',
  'Innsendingen av aksjonærregisteroppgaven feilet.':
    'Submission of the shareholder register return failed.',
  'Kjøper / mottaker': 'Buyer / recipient',
  'Selger / avgiver': 'Seller / transferor',
  'Antall aksjer': 'Number of shares',
  'Kildeskatt (kr, valgfri)': 'Withholding tax (NOK, optional)',
  'Klarte ikke å hente aksjonærregisteroppgaven.':
    'Could not load the shareholder register return.',
  'Klarte ikke å hente prefill fra Skatteetaten.':
    'Could not fetch pre-filled data from Skatteetaten.',
  'Henter fra Brønnøysundregistrene og oppretter aksjeklasse …':
    'Fetching from the Brønnøysund Register Centre and creating share class …',
  'Henter aksjekapital og roller fra Brønnøysundregistrene …':
    'Fetching share capital and roles from the Brønnøysund Register Centre …',
  'Opprettet aksjeklasse 01 Ordinære aksjer fra Brønnøysundregistrene.':
    'Created share class 01 Ordinary shares from the Brønnøysund Register Centre.',
  'Hentet oppdaterte opplysninger fra Brønnøysundregistrene.':
    'Fetched updated details from the Brønnøysund Register Centre.',
  'Klarte ikke å hente opplysninger fra Brønnøysundregistrene.':
    'Could not fetch details from the Brønnøysund Register Centre.',
  'Klarte ikke å lagre aksjonæren.': 'Could not save the shareholder.',
  'Klarte ikke å lagre hendelsen.': 'Could not save the event.',
  'Klarte ikke å opprette aksjeklassen.': 'Could not create the share class.',
  'Klarte ikke å slette aksjeklassen.': 'Could not delete the share class.',
  'Klarte ikke å slette aksjonæren.': 'Could not delete the shareholder.',
  'Klarte ikke å slette hendelsen.': 'Could not delete the event.',
  'Ordinære aksjer': 'Ordinary shares',
  'Sender hovedskjema og underskjemaer til Skatteetaten …':
    'Submitting main form and sub-forms to Skatteetaten …',
  Person: 'Individual',
  Utenlandsk: 'Foreign',
  'Bekreftet mottatt av Skatteetaten': 'Confirmed received by Skatteetaten',
  'Feilet under innsending': 'Failed during submission',
  'Sendt (ikke bekreftet)': 'Submitted (unconfirmed)',
  'Mangler fødselsnummer': 'Missing national ID number',
  'Mangler org.nr.': 'Missing org. no.',

  // =========================================================================
  // /arsavslutning/: Year-end closing
  // =========================================================================
  'Disponér årets resultat mot egenkapitalen og lås regnskapsåret med full forhåndsvisning før du bekrefter.':
    'Allocate net profit or loss for the year to equity and lock the financial year with a full preview before confirming.',
  'Før du avslutter året (AS og enkeltpersonforetak)':
    'Before closing the year (AS and sole proprietorships)',
  'Et aksjeselskap og et enkeltpersonforetak avslutter året ulikt, og Myntos velger riktig oppsett automatisk ut fra organisasjonsformen i Enhetsregisteret.':
    'Limited companies (AS) and sole proprietorships (ENK) close the year differently, and Myntos automatically selects the right method based on the legal form in Enhetsregisteret.',
  'Årets avskrivninger fører du først, under':
    "Record this year's depreciation first under",
  '. Forskuddsbetalte kostnader og forskuddsfakturert inntekt fordeler du over måneder under':
    '. Spread prepaid expenses and deferred revenue across months under',
  ', og endring i varelager eller enkeltjusteringer fører du som':
    ', and record inventory changes or one-off adjustments as',
  'manuelt bilag': 'a manual journal entry',
  'datert 31. desember.': 'dated 31 December.',
  'Gården teller buskap, fôr og korn under':
    'The farm counts livestock, feed, and grain under',
  ', og fører private uttak under': ', and records private withdrawals under',
  ', før året avsluttes.': ', before closing the year.',
  'Henter årsavslutning …': 'Loading year-end closing …',
  'Endring utsatt skatt (8320)': 'Change in deferred tax (8320)',
  Organisasjonsform: 'Legal form',
  'Betalbar skatt for året': 'Tax payable for the year',
  'Føres som kostnad på 8300 og gjeld på 2500 før resultatet disponeres.':
    'Posted as an expense to account 8300 and a liability to account 2500 before allocating net income.',
  'Midlertidige forskjeller per 31.12': 'Temporary differences as of 31 Dec',
  '(valgfritt, utsatt skatt 22 %)': '(optional, deferred tax 22%)',
  'La stå tomt for uendret': 'Leave blank for unchanged',
  'Positivt tall gir utsatt skatteforpliktelse på konto 2120 (22 %). Negativt tall gir grunnlag for utsatt skattefordel på konto 1070. Endringen føres mot konto 8320.':
    'A positive figure produces a deferred tax liability on account 2120 (22%). A negative figure gives a basis for a deferred tax asset on account 1070. The change is posted to account 8320.',
  'Balansefør utsatt skattefordel på konto 1070 (etter NRS 8 kan små foretak la denne stå uavkrysset og sette 1070 til 0 kr).':
    'Recognise deferred tax asset on account 1070 (under NRS 8, small enterprises may leave this unchecked and set 1070 to NOK 0).',
  'Resultatet er null, så ingenting føres. Året låses likevel.':
    'Net income is zero, so no allocation entry is posted. The year will still be locked.',
  'Jeg har gått gjennom tallene og posteringene over. Etter avslutningen kan ingenting føres i året, for noen av dem som har tilgang til regnskapet.':
    'I have reviewed the figures and postings above. After closing, nothing can be posted to this year by anyone with access to the books.',
  'Det er eier eller administrator av selskapet som avslutter et regnskapsår.':
    'Only an owner or administrator of the company can close a financial year.',
  'Året er avsluttet': 'The year is closed',
  'Skattemeldingen for året kontrollerer og sender du under':
    'You validate and submit the tax return for the year under',
  'Trenger du å føre noe i året, kan det gjenåpnes. Avslutningen blir da reversert, ikke slettet, og gjenåpningen loggføres med navn og begrunnelse. Er årsregnskapet fastsatt, skal feilen i stedet rettes i inneværende år.':
    'If you need to make additional entries in this year, it can be reopened. The closing entry will be reversed rather than deleted, and the reopening is logged with your name and reason. If the annual accounts have already been adopted, any error should instead be corrected in the current year.',
  'Årsregnskapet for året er ikke fastsatt.':
    'The annual accounts for this year have not yet been adopted.',
  'Gjenåpne året': 'Reopen year',
  Oppløsning: 'Dissolution',
  'Skattemeldingen for året sendes som forhåndsfastsetting, så snart året er avsluttet:':
    'The tax return for the year is submitted as an advance assessment as soon as the year is closed:',
  'Angre avslutningen ved oppløsning': 'Undo dissolution closing',
  'Er selskapet oppløst?': 'Is the company dissolved?',
  'Når et aksjeselskap er oppløst og det som var igjen er utbetalt til aksjonærene, slutter regnskapet den dagen det siste skjedde, ikke 31. desember. Da kan året avsluttes dagen etter, og skattemeldingen for året sendes før selskapet slettes (forhåndsfastsetting).':
    'When a limited company (AS) is dissolved and remaining assets have been distributed to shareholders, the accounting period ends on the day of the final transaction rather than 31 December. The year can then be closed the following day and the tax return submitted before deregistration (advance assessment).',
  'Før først alt som skjedde i selskapet, også utbetalingen til aksjonærene. Ingenting kan føres etter dagen du velger, og det åpnes ikke noe nytt år etter dette.':
    'First record every transaction in the company, including the final distribution to shareholders. Nothing can be posted after the date you choose, and no new financial year will be opened afterwards.',
  'Siste dag i regnskapet': 'Final day of the accounts',
  'Dagen det siste skjedde i selskapet, som regel utbetalingen til aksjonærene. Ikke nødvendigvis dagen Brønnøysundregistrene slettet det.':
    'The day of the last transaction in the company, usually the distribution to shareholders. Not necessarily the date Brønnøysundregistrene deleted it.',
  'Selskapet er oppløst.': 'The company is dissolved.',
  'Avslutt regnskapet ved oppløsningen': 'Close accounts upon dissolution',
  Logg: 'Audit log',

  // Dynamic strings for /arsavslutning/
  'Bekreft at selskapet er oppløst.': 'Confirm that the company is dissolved.',
  'Bekreft at årsregnskapet ikke er fastsatt.':
    'Confirm that the annual accounts have not been adopted.',
  'Midlertidige forskjeller må være et gyldig tall (kan være negativt).':
    'Temporary differences must be a valid number (may be negative).',
  'Skattebeløpet kan ikke leses.': 'The tax amount cannot be read.',
  'Velg siste dag i regnskapet.': 'Select the final day of the accounts.',
  'Vi fikk ikke avsluttet året.': 'Could not close the year.',
  'Vi fikk ikke gjenåpnet året.': 'Could not reopen the year.',
  'Vi fikk ikke hentet året.': 'Could not load the year.',
  'Vi fikk ikke angret.': 'Could not undo.',
  'Vi fikk ikke avsluttet regnskapet.': 'Could not close the accounts.',
  'Vi fikk ikke hentet selskapet.': 'Could not load the company.',
  'etter det, og det åpnes ikke noe nytt år.':
    'after that date, and no new financial year will be opened.',

  // =========================================================================
  // /buskap/: Livestock and farm inventory
  // =========================================================================
  'Buskap og lager | Myntos': 'Livestock and inventory | Myntos',
  'Tell dyr, fôr og korn per 31. desember, så beregner Myntos verdien etter takseringsreglene og fører endringen som ett bilag.':
    'Count livestock, feed, and grain as of 31 December, and Myntos calculates the value under the Norwegian tax valuation rules and posts the change as a single voucher.',
  'Henter buskap og skattekort …': 'Loading livestock and farm tax schedule …',
  'Landbruk er ikke slått på': 'Agriculture is not enabled',
  'Buskap og lager hører til landbrukstillegget. Slå det på under':
    'Livestock and inventory is part of the agriculture add-on. Enable it under',
  ', i kortet «Landbruk».': ', in the "Agriculture" card.',
  'Ført telling': 'Recorded count',
  Hva: 'Item',
  Verdsetting: 'Valuation',
  'Per enhet': 'Per unit',
  'Rett tellingen': 'Correct count',
  'En ført telling endres ikke. Retting reverserer bilaget og fører den nye tellingen i samme operasjon, så begge står i regnskapet med lenke mellom seg.':
    'A posted count is never overwritten. Correcting reverses the voucher and posts the new count in one operation, keeping both linked in the ledger.',
  'Telling 31. desember': 'Count as of 31 December',
  'Inngående 1. januar': 'Opening balance 1 January',
  'Verdi per enhet': 'Value per unit',
  'Legg til inngående linje': 'Add opening line',
  'Telt 31. desember': 'Counted 31 December',
  'Verdi per enhet fylles bare inn for kostpris og oppgitt verdi. Normalverdien er årets sats, og kyr, avlsgriser, sauer og geiter fra inngående balanse får gjennomsnittet av de voksne dyrene der. Konto kan stå tom: buskap føres på 1450, innkjøpte varer på 1400 og egenproduserte på 1490. Tell også det som er borte, med 0.':
    'Value per unit is only filled in for cost price and declared value. Standard value uses this year’s official rate, and cows, breeding pigs, sheep, and goats carried from opening balance receive the average of adult animals there. Account may be left blank: livestock posts to 1450, purchased supplies to 1400, and home-grown produce to 1490. Also record depleted items with 0.',
  'Per konto': 'By account',
  'I regnskapet': 'In the ledger',
  Telt: 'Counted',
  Bilaget: 'The voucher',
  'Tellingen endrer ingen verdier, så den lagres uten bilag.':
    'The count does not change any values, so it is saved without a voucher.',
  'Før tellingen': 'Post count',
  'Jordbrukskonto, tømmerkonto og jordbruksfradrag':
    'Farming equalisation account, forestry account, and agricultural allowance',
  'Skattemessige utjevningskontoer og jordbruksfradrag for enkeltpersonforetak (ENK) med landbruk. Tallene fører ikke bilag i regnskapet, men blir med i næringsspesifikasjonen og den personlige skattemeldingen under':
    'Tax equalisation accounts and agricultural allowance for sole proprietorships (ENK) in farming. These figures do not create bookkeeping vouchers, but are included in the business specification and personal tax return under',
  Driftsenhet: 'Farm unit',
  'Kommunenummer (4 siffer)': 'Municipality number (4 digits)',
  'f.eks. 3403': 'e.g. 3403',
  'Jordbrukskonto (skatteloven § 14-82)':
    'Farming equalisation account (Tax Act § 14-82)',
  'Bruk jordbrukskonto i næringsspesifikasjonen for dette året':
    'Use farming equalisation account in the business specification for this year',
  'Inngående saldo (kr)': 'Opening balance (NOK)',
  'Overført fra årets jordbruksdrift (kr)':
    "Transferred from this year's farming operations (NOK)",
  'Sats for inntekts-/fradragsføring (%)': 'Income/deduction rate (%)',
  'Lovfestet sats': 'Statutory rate',
  'Tømmerkonto (skatteloven § 14-81)': 'Forestry account (Tax Act § 14-81)',
  'Bruk tømmerkonto i næringsspesifikasjonen for dette året':
    'Use forestry account in the business specification for this year',
  'Overført fra skogbruk (kr)': 'Transferred from forestry (NOK)',
  'Minst 20 %': 'At least 20%',
  'Jordbruksfradrag (skatteloven § 8-1)':
    'Agricultural allowance (Tax Act § 8-1)',
  'Vilkår for jordbruksfradrag er oppfylt':
    'Conditions for the agricultural allowance are met',
  'Overstyrt grunnlag (valgfritt, kr)': 'Override basis (optional, NOK)',
  'Tom = beregnet fra regnskapet': 'Blank = calculated from the ledger',
  'Ektefelleandel (%)': 'Spouse share (%)',

  // Dynamic strings for /buskap/
  Buskap: 'Livestock',
  'Egenproduserte varer (fôr, korn, poteter)':
    'Home-grown produce (feed, grain, potatoes)',
  'Innkjøpt fôr, gjødsel og såvarer': 'Purchased feed, fertiliser, and seeds',
  Normalverdi: 'Standard value',
  'Gjennomsnitt av voksne dyr': 'Average of adult animals',
  'Oppgitt verdi': 'Declared value',
  Fradragsføring: 'Deduction',
  Inntektsføring: 'Income inclusion',
  'Første år i Myntos: før inn dyrene og lageret slik de sto i fjorårets liste, med verdien de hadde der. Gjennomsnittet for voksne dyr regnes av disse linjene.':
    "First year in Myntos: enter animals and inventory as they stood on last year's list, with their values from then. The average for adult animals is calculated from these lines.",
  'Grunnlag på jordbrukskonto': 'Farming account basis',
  'Grunnlag på tømmerkonto': 'Forestry account basis',
  'Inngående saldo (jordbrukskonto)': 'Opening balance (farming account)',
  'Inngående saldo (tømmerkonto)': 'Opening balance (forestry account)',
  'Jordbrukskonto, tømmerkonto og jordbruksfradrag gjelder bare enkeltpersonforetak (ENK).':
    'Farming equalisation account, forestry account, and agricultural allowance only apply to sole proprietorships (ENK).',
  'Overført fra skogbruk': 'Transferred from forestry',
  'Overført fra årets jordbruksdrift': "Transferred from this year's farming",
  'Sats for tømmerkonto': 'Forestry account rate',
  'Sats for jordbrukskonto': 'Farming account rate',
  'Selskapet har ikke noe regnskapsår i Myntos ennå.':
    'This company does not have a financial year in Myntos yet.',
  'Skattemessig effekt på resultatet': 'Tax effect on net income',
  'Tellingen er lagret. Den endret ingen verdier, så det ble ikke noe bilag.':
    'The count has been saved. It did not change any values, so no voucher was created.',
  'Trekke tilbake tellingen? Bilaget reverseres og blir stående i regnskapet.':
    'Withdraw this count? The voucher will be reversed and remain in the ledger.',
  'Estimert jordbruksfradrag totalt': 'Estimated total agricultural allowance',
  'Etter reglene': 'Statutory',
  'Grunnlag for beregning': 'Calculation basis',
  'Overstyrt grunnlag': 'Overridden basis',
  'Rettet telling': 'Corrected count',
  'Trukket tilbake': 'Withdrawn',
  'Tellingen er trukket tilbake, og bilaget er reversert.':
    'The count has been withdrawn and the voucher reversed.',
  'Vi fikk ikke ført tellingen.': 'Could not post the count.',
  'Vi fikk ikke hentet tellingen.': 'Could not load the count.',
  'Vi fikk ikke kontrollert tellingen.': 'Could not validate the count.',
  'Vi fikk ikke lagret skattekortet.': 'Could not save the farm tax schedule.',
  'Vi fikk ikke trukket tilbake tellingen.': 'Could not withdraw the count.',

  // =========================================================================
  // /frister/: Deadlines
  // =========================================================================
  'Hent frister fra Skatteetaten': 'Fetch deadlines from Skatteetaten',
  'Meldinger og krav →': 'Messages & tax claims →',
  'Alle lovpålagte frister hos Skatteetaten og Brønnøysundregistrene det neste året, samlet på ett sted.':
    'All statutory deadlines at Skatteetaten and Brønnøysundregistrene for the coming year, gathered in one place.',
  'Henter fristene …': 'Loading deadlines …',
  'Selskapet er ikke registrert i Merverdiavgiftsregisteret, så det har ingen mva-frister.':
    'This company is not registered in the VAT Register, so it has no VAT deadlines.',
  'Mva-registrerte selskaper må også levere 0 kr-melding for terminer uten bilag. Merk dem som sendt fra annet program eller lever 0 kr-melding under Mva-melding.':
    'VAT-registered companies must also file a 0 kr return for periods with no vouchers. Mark them as filed from another program or submit a 0 kr return under VAT return.',
  'Se terminene →': 'View periods →',
  Hvor: 'Where',
  'Abonner i kalender (.ics)': 'Subscribe in calendar (.ics)',
  'Få selskapets lovpålagte frister rett inn i Apple Kalender, Google Kalender eller Outlook, med påminnelser 7 dager og 1 dag før fristen. Kalenderen inneholder bare frister og selskapsnavn, aldri beløp eller regnskapstall.':
    "Get the company's statutory deadlines straight into Apple Calendar, Google Calendar, or Outlook, with reminders 7 days and 1 day before each deadline. The calendar contains only deadlines and company name, never amounts or financial figures.",
  'Ikke aktiv': 'Inactive',
  'Din unike kalenderlenke (vises bare denne gangen)':
    'Your unique calendar link (shown this once only)',
  'Lim inn lenken som «abonnement» eller «fra URL» i kalenderprogrammet ditt. Kommer lenken på avveie, lag en ny lenke eller deaktiver den her.':
    'Paste the link as a "subscription" or "from URL" in your calendar app. If the link is ever exposed, generate a new link or disable it here.',
  'Aktiver kalenderlenke': 'Enable calendar link',
  'Lag ny lenke (roter)': 'Generate new link (rotate)',
  'Deaktiver kalenderlenke': 'Disable calendar link',
  'Bare eier eller administrator kan aktivere, rotere eller deaktivere kalenderlenken.':
    'Only an owner or administrator can enable, rotate, or disable the calendar link.',
  'Vil du hente eventuelle utsatte eller selskapsspesifikke frister direkte fra Skatteetaten? Aktiver Altinn-systembruker under':
    'Want to fetch deferred or company-specific deadlines directly from Skatteetaten? Enable an Altinn system user under',
  'A-meldingen (den 5. hver måned) og sammenstillingsoppgaven (1. februar) vises automatisk for selskaper som har registrert ansatte eller bokført lønn i Myntos. Er forskuddsskatten for et år null, er det ingenting å betale på de datoene. Faller en frist hos Skatteetaten på helg eller norsk offentlig helligdag (faste og bevegelige helligdager), flyttes datoen automatisk til neste norske virkedag (skatteforvaltningsloven § 5-5 / domstolloven § 149). Årsregnskapet til Regnskapsregisteret har fast frist 31. juli også når datoen faller på helg. Se også':
    'The A-melding (5th of each month) and annual employee summary (1 February) appear automatically for companies with registered employees or posted payroll in Myntos. If advance tax for a year is zero, nothing is due on those dates. When a Skatteetaten deadline falls on a weekend or Norwegian public holiday (fixed or movable), the date is automatically moved to the next Norwegian business day (Tax Administration Act § 5-5 / Courts of Justice Act § 149). Annual accounts to Regnskapsregisteret have a fixed 31 July deadline even when it falls on a weekend. See also',
  'for brev fra Altinn og krav hos Skatteetaten.':
    'for letters from Altinn and tax claims at Skatteetaten.',

  // Dynamic strings for /frister/
  'Henter fra Skatteetaten …': 'Fetching from Skatteetaten …',
  'Klarte ikke å hente frister fra Skatteetaten.':
    'Could not fetch deadlines from Skatteetaten.',
  'Kunne ikke deaktivere kalenderlenken.': 'Could not disable the calendar link.',
  'Kunne ikke opprette kalenderlenke.': 'Could not create calendar link.',
  'Ny kalenderlenke er laget. Den gamle lenken slutter å virke med en gang.':
    'A new calendar link has been generated. The old link stops working immediately.',
  'Om årsregnskapet er mottatt, ser Myntos i Enhetsregisteret, sist':
    'Myntos checks Enhetsregisteret to see whether annual accounts have been received, last checked',
  'selskapet slettes, uten en fast dato, og står derfor ikke i listen. Den sendes under':
    'the company is deregistered, without a fixed date, so it is not shown in the list. Submit it under',
  'Hentet offisielle frister fra Skatteetaten. Datoer fra Skatteetaten overstyrer beregnede lovfrister.':
    'Fetched official deadlines from Skatteetaten. Dates from Skatteetaten override calculated statutory deadlines.',
  'Kalenderlenken er aktivert. Kopier den og legg den til som kalenderabonnement.':
    'Calendar link enabled. Copy it and add it as a calendar subscription.',
  'Kalenderlenken er deaktivert og vil ikke lenger oppdatere eksterne kalendere.':
    'Calendar link disabled and will no longer update external calendars.',
  'Kalenderlenken er kopiert til utklippstavlen.':
    'Calendar link copied to clipboard.',
  'Merket lenken slik at du kan kopiere den manuelt.':
    'Selected the link so you can copy it manually.',
  'Vi fikk ikke hentet fristene.': 'Could not load deadlines.',
  'Over fristen': 'Past deadline',
  'Mottatt i Regnskapsregisteret': 'Received by Regnskapsregisteret',
  'Levert (Skatteetaten)': 'Submitted (Skatteetaten)',
  'Sendt fra Myntos': 'Submitted from Myntos',
  'Ikke sendt ennå': 'Not submitted yet',
  Beregnet: 'Calculated',
  'i dag': 'today',
  'i morgen': 'tomorrow',
  'i går': 'yesterday',
  'Til mva-meldingen': 'Go to VAT return',
  'Til a-meldingen': 'Go to A-melding',
  'Til sammenstillingsoppgaven': 'Go to annual summary',
  'Til skattemeldingen': 'Go to tax return',
  'Til aksjonærregisteroppgaven': 'Go to shareholder register return',
  'Til årsregnskapet': 'Go to annual accounts',

  // =========================================================================
  // /meldinger/: Altinn messages & Skatteetaten claims
  // =========================================================================
  'Meldinger, kvitteringer og skatteoppgjør fra Altinn (Dialogporten), samt oversikt over krav, betalinger og tilgodebeløp hos Skatteetaten for dette selskapet.':
    'Messages, receipts, and tax assessments from Altinn (Dialogporten), plus an overview of claims, payments, and refunds at Skatteetaten for this company.',
  'Henter meldinger og krav …': 'Loading messages and tax claims …',
  'Meldinger fra Altinn (Dialogporten)': 'Messages from Altinn (Dialogporten)',
  'Brev fra Skatteetaten, skatteoppgjør og kvitteringer for innsendt mva-melding, skattemelding, RF-1086 og årsregnskap.':
    'Letters from Skatteetaten, tax assessments, and receipts for submitted VAT returns, tax returns, RF-1086, and annual accounts.',
  'Åpne innboks i Altinn ↗': 'Open Altinn inbox ↗',
  'Oppdater meldinger': 'Refresh messages',
  'Alle avsendere': 'All senders',
  'Krever handling': 'Action required',
  'Søk i meldinger': 'Search messages',
  'F.eks. skatteoppgjør eller mva': 'E.g. tax assessment or VAT',
  'Ingen meldinger funnet i Altinn for dette selskapet med gjeldende filter.':
    'No messages found in Altinn for this company with the current filter.',
  'Last inn flere meldinger': 'Load more messages',
  'Krav og betalinger (Skatteetaten)': 'Tax claims and payments (Skatteetaten)',
  'Åpne krav med forfallsdato, KID og kontonummer, samt tilgodebeløp og betalinger siste 12 måneder.':
    'Open claims with due date, KID reference, and bank account number, plus refunds and payments from the last 12 months.',
  'Oppdater krav og betalinger': 'Refresh claims and payments',
  Utestående: 'Outstanding',
  'Innbetalt i perioden': 'Paid in period',
  'Netto saldo': 'Net balance',
  'Åpne krav': 'Open claims',
  'KID og konto': 'KID & account',
  'Ingen åpne krav registrert hos Skatteetaten.':
    'No open claims registered at Skatteetaten.',
  Tilgodebeløp: 'Refunds / credits',
  Betalinger: 'Payments',
  'Ingen registrerte inn- eller utbetalinger i perioden.':
    'No payments or refunds recorded in this period.',

  // Dynamic strings for /meldinger/
  'Henter detaljer fra Altinn …': 'Loading details from Altinn …',
  'Ingen ekstra detaljer registrert i Dialogporten. Åpne meldingen i Altinn for full visning.':
    'No additional details registered in Dialogporten. Open the message in Altinn for the full view.',
  'Klarte ikke å hente detaljer for meldingen.':
    'Could not load message details.',
  'Klarte ikke å hente krav og betalinger fra Skatteetaten.':
    'Could not load tax claims and payments from Skatteetaten.',
  'Klarte ikke å hente meldinger fra Altinn.':
    'Could not load messages from Altinn.',
  'Krav og betalinger fra Skatteetaten er ikke tilgjengelig nå.':
    'Tax claims and payments from Skatteetaten are unavailable right now.',
  'Meldinger fra Altinn er ikke tilgjengelige nå.':
    'Messages from Altinn are unavailable right now.',
  'Vi fikk ikke hentet meldinger og krav.':
    'Could not load messages and tax claims.',
  'Ikke oppgitt': 'Not specified',
  'Meldinger i saken': 'Messages in this case',
  'Skjul detaljer': 'Hide details',
  Informasjon: 'Information',
  Skatteoppgjør: 'Tax assessment',
  'Krav og betalinger': 'Tax claims and payments',
  'Altinn-tjeneste': 'Altinn service',
  'Delvis betalt': 'Partially paid',
  Åpent: 'Open',

  // =========================================================================
  // /mva/: VAT return (MVA-melding)
  // =========================================================================
  'Kontroller og send mva-meldingen linje for linje til Skatteetaten. Uttak, tap på krav og justeringer føres under':
    'Review and submit your VAT return line by line to Skatteetaten. Withdrawals, bad debt write-offs, and adjustments are recorded under',
  'MVA-justeringer': 'VAT adjustments',
  'Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret, og da sendes det ingen alminnelig mva-melding. Kjøper selskapet fjernleverbare tjenester fra utlandet, kan du velge «Omvendt avgiftsplikt» under. Er registreringen feil, rett den under':
    'This company is not marked as registered in the VAT Register, so no ordinary VAT return is filed. If the company purchases remote services from abroad, select "Reverse charge" below. If the registration status is incorrect, update it under',
  'Henter mva-meldingen …': 'Loading VAT return …',
  Terminlengde: 'VAT period length',
  Meldingstype: 'Return type',
  'Mva-registrert fra': 'VAT-registered from',
  'Fjern dato': 'Clear date',
  'Mva-registrert til og med': 'VAT-registered through',
  'Om terminlengde, omvendt avgiftsplikt og registreringsdatoer':
    'About period length, reverse charge, and registration dates',
  'Annenhver måned er det vanlige. Månedlig og årlig termin får man etter søknad hos Skatteetaten. Selskaper som ikke er mva-registrert, men kjøper fjernleverbare tjenester fra utlandet (mval § 3-30), velger «Omvendt avgiftsplikt» med kvartalsvis rapportering. Registreringsdatoen hentes fra Enhetsregisteret og utelater terminer før selskapet ble mva-registrert. Ved utmelding kan du sette utmeldingsdato slik at korreksjoner på datoer til og med denne dagen beholder mva-kodene.':
    'Bi-monthly is the standard interval. Monthly or annual periods are granted upon application to Skatteetaten. Companies that are not VAT-registered but buy remote services from abroad (VAT Act § 3-30) should select "Reverse charge" with quarterly reporting. The registration date is fetched from Enhetsregisteret and excludes periods prior to registration. Upon deregistration, you can set an end date so corrections dated on or before that day retain their VAT codes.',
  'Oppslag mot Skatteetaten': 'Skatteetaten lookup',
  'Hent registreringsstatus i Merverdiavgiftsregisteret og innsendingsstatus per termin for':
    'Fetch VAT Register registration status and filing status per period for',
  'via Maskinporten.': 'through Maskinporten.',
  'Sjekk MVA-registerstatus': 'Check VAT Register status',
  'Hent innsendingsstatus': 'Fetch filing status',
  'Den andre meldingen': 'Secondary VAT return',
  'Et gårdsbruk, skogbruk eller fiske med annen næring ved siden av (brøyting, gårdsbutikk, maskinutleie) leverer to mva-meldinger når salget i den andre næringen er over 30 000 kroner i året: primærnæringsmeldingen og en alminnelig melding, hver med sine terminer. Sett det bare opp når Skatteetaten har registrert begge.':
    'A farm, forestry, or fishing business with a secondary activity (such as snow ploughing, farm shop, or machinery hire) files two VAT returns when turnover in the secondary activity exceeds NOK 30,000 per year: the primary-industry return and an ordinary return, each with its own periods. Only enable this once Skatteetaten has registered both.',
  'Kontoene avgjør hvilken melding mvaen går i. En kostnad begge næringene bruker, deles ikke av Myntos: hele linjen går i meldingen kontoen hører til, og en konto som ikke står i listen, går i hovedmeldingen. Avgjør selv (gjerne med regnskapsføreren) hvilken melding kostnaden hører til, og før den på den kontoen, eller del den på to linjer på to kontoer.':
    'The accounts determine which return each VAT line belongs to. Shared expenses are not split automatically by Myntos: the full line goes into the return assigned to that account, and any unlisted account goes into the main return. Decide (with your accountant if needed) which return an expense belongs to and post it to that account, or split it across two lines on two accounts.',
  'Fra og med': 'Effective from',
  'Kontonumrene salget og kostnadene i den andre næringen føres på, skilt med komma. Legg dem til under':
    'Account numbers used for revenue and expenses in the secondary business, separated by commas. Add them under',
  'Lagre den andre meldingen': 'Save secondary return',
  'Fjern den andre meldingen': 'Remove secondary return',
  'Fristen er passert, og ingenting er sendt for terminen.':
    'The deadline has passed, and nothing has been submitted for this period.',
  'Selskapet leverer to mva-meldinger. En kostnad går i sin helhet i meldingen kontoen hører til; Myntos deler ikke kostnader begge næringene bruker.':
    'This company submits two VAT returns. Each expense goes in full to the return its account belongs to; Myntos does not split shared expenses automatically.',
  Angre: 'Undo',
  'Sendt fra et annet program?': 'Submitted from another program?',
  'Har du allerede levert mva-melding utenfor Myntos?':
    'Already submitted a VAT return outside Myntos?',
  'Åpne terminen med «Se meldingen» for å merke den som sendt og lukke mva-kontoene, eller hent tidligere meldinger fra Altinn.':
    'Open the period with "View return" to mark it as filed and close the VAT accounts, or import previous returns from Altinn.',
  'Åpne terminen med «Se meldingen» for å merke den som sendt og lukke mva-kontoene, merk alle avsluttede terminer i året på en gang, eller hent tidligere meldinger fra Altinn.':
    'Open a period with "View return" to mark it as filed and close the VAT accounts, mark all ended periods for the year at once, or import previous returns from Altinn.',
  'Merk alle avsluttede terminer': 'Mark all ended periods',
  'Merk alle som sendt fra annet program': 'Mark all as filed from another program',
  'Merk hele året som sendt fra annet program': 'Mark the entire year as filed from another program',
  'Mva-registrerte selskaper må også levere 0 kr-melding for terminer uten bilag. Har du allerede levert dem i et annet program, kan du merke alle på en gang, eller åpne en termin under for å levere 0 kr-melding her.':
    'VAT-registered companies must also submit a 0 kr return for periods with no vouchers. If you have already filed them in another program, you can mark all of them at once, or open a period below to file a 0 kr return here.',
  'Vis terminer uten bilag': 'Show periods with no vouchers',
  'Angre merking som sendt fra annet program': 'Undo "filed from another program" mark',
  'Termin:': 'Period:',
  'Reverser også oppgjørsbilaget nå': 'Also reverse the settlement voucher now',
  'Oppretter et motbilag som nullstiller oppgjørsbilaget på konto 2740. Begge bilag blir stående i regnskapet med lenke mellom seg.':
    'Posts a mirror reversal voucher that cancels the settlement voucher on account 2740. Both vouchers remain linked in the ledger.',
  'Angre merking': 'Undo mark',
  'Merk som sendt fra annet program': 'Mark as filed from another program',
  'Om merker for tidligere år og annet program': 'About badges for previous years and other programs',
  'Påvirker ikke regnskapet:': 'Does not affect your accounts:',
  'Merker på denne siden for terminer som er sendt fra et annet program er kun til oversikt. De endrer ikke bokførte bilag, avsluttede regnskapsår eller saldoen i inneværende år.':
    'Badges on this page for periods filed from another program are informational only. They do not change posted vouchers, closed financial years, or balances in the current year.',
  'Hvorfor bare noen terminer viser «Betalt»:': 'Why only some periods show "Paid":',
  'Myntos kjenner igjen betalingen automatisk bare når det finnes et enkelt betalingsbilag på konto 2740 etter terminslutt som matcher beløpet på øret. Hvis det forrige programmet delte opp betalingen, slo sammen flere terminer, rundet av annerledes eller førte den på en annen konto, vises ikke merket selv om mva er betalt.':
    'Myntos automatically recognises a payment only when there is a single payment voucher on account 2740 after the period ends that matches the amount to the exact øre. If your previous program split a payment, combined multiple periods, rounded differently, or posted it to another account, the badge will not appear even though VAT is paid.',
  'Hvorfor «Historisk avvik» eller «Avvik mot Myntos» kan vises:':
    'Why "Historical difference" or "Discrepancy vs. Myntos" may appear:',
  'Merket sammenligner det som ble rapportert fra det forrige programmet mot mva-kodede bilag som er importert for terminen. Det skyldes ikke manglende betaling, men typisk manuelle årsoppgjørsposteringer rett på 2700 eller 2710 uten mva-kode, eller bilag ført etter at meldingen ble levert.':
    'This badge compares what was reported from the previous program against the VAT-coded vouchers imported for the period. It is not caused by missing payments, but typically by manual year-end adjustments posted directly to 2700 or 2710 without a VAT code, or vouchers dated after the return was filed.',
  'Historisk avvik': 'Historical difference',
  'Hent fra Altinn eller XML': 'Import from Altinn or XML',
  'Ble terminen sendt fra programmet du brukte før, merk den her. Da regnes den ikke som forsinket, og Myntos sender ikke en ny melding som ville erstattet den.':
    'If this period was filed from your previous accounting software, mark it here. It will not be flagged as overdue, and Myntos will not submit a new return that would replace it.',
  'Ble terminen sendt fra et annet program eller direkte hos Skatteetaten, merk den her. Da regnes den ikke som forsinket, og Myntos sender ikke en ny melding som ville erstattet den.':
    'If this period was filed from another program or directly with Skatteetaten, mark it here. It will not be flagged as overdue, and Myntos will not submit a new return that would replace it.',
  'Sendt dato': 'Submission date',
  'Det det andre programmet sendte: positivt å betale, negativt til gode.':
    'Amount filed by the other program: positive if payable, negative if refundable.',
  'Det som ble levert: positivt å betale, negativt til gode.':
    'Amount filed: positive if payable, negative if refundable.',
  'Bokfør også mva-oppgjøret i regnskapet': 'Also post the VAT settlement to the ledger',
  'Lukker mva-kontoene for terminen mot oppgjørskontoen, slik at betalingen til Skatteetaten stemmer. La stå avkrysset hvis du har ført bilagene for terminen i Myntos.':
    'Closes the period VAT accounts against the VAT settlement account so your payment to Skatteetaten matches. Leave checked if you recorded the period vouchers in Myntos.',
  'Bokfør også mva-oppgjøret i regnskapet for nye terminer (lukker mva-kontoene)':
    'Also post the VAT settlement to the ledger for newly marked periods (closes VAT accounts)',
  'Bokfør også mva-oppgjøret i regnskapet (lukker mva-kontoene for terminen)':
    'Also post the VAT settlement to the ledger (closes the period VAT accounts)',
  'Mva-oppgjøret for terminen er bokført i regnskapet.':
    'The VAT settlement for this period has been posted to the ledger.',
  'Koblet til importert mva-oppgjør fra tidligere program.':
    'Linked to the imported VAT settlement from your previous program.',
  'Merk som sendt fra et annet program': 'Mark as filed from another program',
  'Regnskapet for terminen er endret etter at meldingen ble sendt. Tallene under er slik de er nå. Send en ny melding for terminen, så erstatter den den forrige.':
    'The books for this period have changed since the return was submitted. The figures below reflect the current ledger. Submit a new return for the period to replace the previous one.',
  'Ingenting å rapportere i terminen. Meldingen skal likevel sendes, med null.':
    'Nothing to report for this period. A nil return must still be submitted.',
  'Avstemming og avvikskontroll': 'Reconciliation and anomaly check',
  'Ingen avvik funnet': 'No discrepancies found',
  'Innsending fra Myntos er ikke satt opp her. Last ned meldingen som XML og last den opp i Skatteetatens portal for mva-meldingen.':
    'Direct submission from Myntos is not configured here. Download the return as XML and upload it in Skatteetaten’s VAT return portal.',
  'Meldingen for terminen er sendt. Endrer du regnskapet for terminen senere, kan du sende en ny melding her, og den erstatter den forrige.':
    'The return for this period has been submitted. If you later change the books for this period, you can submit a replacement return here.',
  'Merknad til Skatteetaten': 'Note to Skatteetaten',
  'Bare hvis et tall trenger en forklaring. Kontrollen sier fra når den vil ha en.':
    'Only if a figure requires explanation. Validation will let you know when one is expected.',
  'Kontroller og send mva-meldingen': 'Validate and submit VAT return',
  'Kun kontroller hos Skatteetaten': 'Validate only with Skatteetaten',
  'Kontroller hos Skatteetaten': 'Validate with Skatteetaten',
  'Myntos kontrollerer meldingen hos Skatteetaten først. Uten avvik sendes den inn med en gang. Ved merknader eller feil stoppes innsendingen slik at du kan se over svaret først.':
    'Myntos validates the return with Skatteetaten first. If there are no discrepancies, it is submitted immediately. If there are warnings or errors, submission pauses so you can review the response first.',
  'Kontrollen sender ingenting inn. Du ser svaret før du bestemmer deg.':
    'Validation does not submit anything. You see the response before deciding.',
  'Du logger inn med ID-porten først, og handlingen fortsetter automatisk når du er tilbake.':
    'You will sign in with ID-porten first, and the action will continue automatically once you return.',
  'Du logger inn med ID-porten først, og kontrollen fortsetter når du er tilbake.':
    'You will sign in with ID-porten first, and validation will continue once you return.',
  'Henter kvittering og betalingsinformasjon fra Skatteetaten …':
    'Fetching receipt and payment details from Skatteetaten …',
  'Kvittering og betalingsinformasjon fra Skatteetaten er lagret.':
    'Receipt and payment details from Skatteetaten have been saved.',
  'Kvitteringen er ikke klar hos Skatteetaten ennå. Bruk «Hent kvittering» igjen om litt.':
    'The receipt is not ready at Skatteetaten yet. Click "Fetch receipt" again in a moment.',
  'Kvitteringen er ikke klar hos Skatteetaten ennå. Prøv igjen om litt.':
    'The receipt is not ready at Skatteetaten yet. Please try again in a moment.',
  'Kontrollerer og sender mva-meldingen til Skatteetaten …':
    'Validating and submitting VAT return to Skatteetaten …',
  'Meldingen er kontrollert uten avvik, sendt inn, og kvitteringen er lagret.':
    'The return passed validation with no discrepancies, was submitted, and the receipt has been saved.',
  'Meldingen er sendt. Kvitteringen hentes automatisk.':
    'The return has been submitted. The receipt is being fetched automatically.',
  'Kontroll og innsending feilet.': 'Validation and submission failed.',
  'Kryss av for bekreftelsen over før du kontrollerer og sender mva-meldingen.':
    'Tick the confirmation box above before validating and submitting the VAT return.',
  'Du er logget inn, men meldingen ble ikke sendt: tallene eller statusen for terminen har endret seg. Se over terminen.':
    'You are signed in, but the return was not submitted because the figures or status for the period changed. Please review the period.',
  'Send inn': 'Submit',
  'Meldinger for terminen': 'Submissions for this period',

  // Dynamic strings for /mva/
  'Det stemmer ikke helt med Myntos. Ble terminen sendt derfra, merk den, og se på forskjellen.':
    'This does not quite match Myntos. If the period was filed from there, mark it and inspect the difference.',
  'Det stemmer med Myntos. Ble terminen sendt derfra, merk den.':
    'This matches Myntos. If the period was filed from there, mark it.',
  'Du er logget inn, men meldingen ble ikke sendt: den står ikke lenger klar. Se over terminen.':
    'You are signed in, but the return was not submitted because it is no longer ready. Please review the period.',
  'Fjernet. Alt går i hovedmeldingen igjen.':
    'Removed. Everything goes to the main VAT return again.',
  'Før betalingen': 'Record payment',
  'Før tilbakebetalingen': 'Record refund',
  'Henter kvitteringen …': 'Fetching receipt …',
  'Ingen kontoer ennå: alt går i hovedmeldingen til kontoene er valgt.':
    'No accounts selected yet: everything goes into the main return until accounts are chosen.',
  'Ingen sluttdato': 'No end date',
  'Klarte ikke å hente MVA-registerstatus.':
    'Could not fetch VAT Register status.',
  'Klarte ikke å hente innsendingsstatus.': 'Could not fetch filing status.',
  'Kunne ikke laste avstemming og avvikskontroll akkurat nå.':
    'Could not load reconciliation and anomaly checks right now.',
  'Myntos kontrollerer og sender ikke terminen mens merkingen står.':
    'Myntos will not validate or submit this period while this marker is active.',
  'Noe er ført på en mva-konto uten mva-kode. Finn bilaget før meldingen sendes.':
    'An entry was posted directly to a VAT account without a VAT code. Locate the voucher before submitting.',
  'Se etter bilag som mangler eller er ført ulikt i de to programmene.':
    'Look for vouchers that are missing or posted differently between the two programs.',
  'Sender inn …': 'Submitting …',
  'Sender meldingen til kontroll …': 'Sending return for validation …',
  'Sendt fra et annet program': 'Filed from another program',
  'Sendt og mottatt': 'Submitted and received',
  'Sendt, venter på kvittering': 'Submitted, awaiting receipt',
  'Skatteetaten fant ingenting å utsette på meldingen.':
    'Skatteetaten found no issues with the return.',
  'Skatteetaten ville avvist denne meldingen. Rett det kontrollen peker på, og kontroller på nytt.':
    'Skatteetaten would reject this return. Fix the issues flagged by validation and validate again.',
  'Uten beløp kan Myntos ikke sammenligne med det det andre programmet sendte.':
    'Without an amount, Myntos cannot compare against what the other program filed.',
  'gjenstår å betale': 'remains payable',
  'skal tilbake til selskapet': 'is to be refunded to the company',
  'å betale': 'payable',
  'til gode': 'refundable',
  'Avvist i kontrollen': 'Rejected in validation',
  'Fra regnskapets start': 'From the start of the books',
  'Hent kvittering': 'Fetch receipt',
  'Hentet fra Skatteetaten (Merverdiavgiftsregisteret)':
    'Fetched from Skatteetaten (VAT Register)',
  'Ikke registrert i Merverdiavgiftsregisteret':
    'Not registered in the VAT Register',
  'Ikke sendt': 'Not submitted',
  'Innsendingen feilet.': 'Submission failed.',
  'Kontrollen feilet.': 'Validation failed.',
  'Kontrollert, ikke sendt': 'Validated, not submitted',
  'Kvittering (PDF)': 'Receipt (PDF)',
  Betalingsinformasjon: 'Payment information',
  Kontrollresultat: 'Validation result',
  'Lokal registreringsstatus (Maskinporten ikke konfigurert eller utilgjengelig)':
    'Local registration status (Maskinporten not configured or unavailable)',
  'Meldingen (XML)': 'Return (XML)',
  'Meldingen er sendt, og kvitteringen er lagret.':
    'The return has been submitted and the receipt has been saved.',
  'Meldingen er sendt. Kvitteringen kommer litt senere.':
    'The return has been submitted. The receipt will arrive shortly.',
  'Merking angret': 'Marker undone',
  'Merkingen er angret. Terminen kan sendes fra Myntos.':
    'Marker undone. The period can now be submitted from Myntos.',
  'Myntos kommer til det samme for terminen.':
    'Myntos arrives at the same figure for this period.',
  'Registreringsdato fjernet.': 'Registration date cleared.',
  'Registreringsdato lagret.': 'Registration date saved.',
  'Registrert i Merverdiavgiftsregisteret': 'Registered in the VAT Register',
  'Se meldingen': 'View return',
  'Sjekker MVA-registerstatus …': 'Checking VAT Register status …',
  'Stoppet underveis': 'Interrupted',
  'Terminen er merket som sendt fra et annet program.':
    'The period has been marked as filed from another program.',
  Tilbakebetalt: 'Refunded',
  'Utmeldingsdato fjernet.': 'Deregistration date cleared.',
  'Utmeldingsdato lagret.': 'Deregistration date saved.',
  'Vi fikk ikke fjernet den.': 'Could not remove it.',
  'Vi fikk ikke hentet kvitteringen.': 'Could not fetch the receipt.',
  'Vi fikk ikke hentet meldingen.': 'Could not load the return.',
  'Vi fikk ikke hentet mva-meldingene.': 'Could not load VAT returns.',
  'Vi fikk ikke hentet terminen.': 'Could not load the VAT period.',
  'Vi fikk ikke lagret registreringsdatoen.':
    'Could not save the registration date.',
  'Vi fikk ikke lagret utmeldingsdatoen.':
    'Could not save the deregistration date.',
  'Vi fikk ikke lagret.': 'Could not save.',
  'Vi fikk ikke merket terminen.': 'Could not mark the period.',
  'ingen avvik': 'no discrepancies',
  Fritatt: 'Exempt',
  Advarsel: 'Warning',
  'Åpne Innboks': 'Open Inbox',
  'Hent tidligere mva-meldinger fra Altinn': 'Import previous VAT returns from Altinn',
  'Bytter du til Myntos midt i året, eller vil avstemme historiske terminer? Synkroniser leverte terminer for':
    'Switching to Myntos mid-year or reconciling historical periods? Sync submitted periods for',
  'fra Altinn og Skatteetaten, eller last opp en mva-melding (XML) du har lastet ned fra Altinn.':
    'from Altinn and Skatteetaten, or upload a VAT return (XML) downloaded from Altinn.',
  'Synkroniser fra Altinn og Skatteetaten': 'Sync from Altinn and Skatteetaten',
  'Henter leverte terminer fra Skatteetaten og Altinn Dialogporten og sammenligner med tallene i Myntos.':
    'Fetches submitted VAT periods from Skatteetaten and Altinn Dialogporten and compares them against Myntos.',
  'Sjekk leverte terminer i Altinn': 'Check submitted periods in Altinn',
  'Merk terminer som levert fra annet program': 'Mark periods as filed from another program',
  'Last opp mva-melding (XML) fra Altinn': 'Upload VAT return (XML) from Altinn',
  'Fungerer uten Altinn-systembruker. Last opp mva-meldingen (mvaMeldingDto XML) for å sammenligne mva-kode for mva-kode mot regnskapet.':
    'Works without an Altinn system user. Upload the VAT return (mvaMeldingDto XML) to compare code by code against the ledger.',
  'Mva-melding (XML)': 'VAT return (XML)',
  'Valgfritt. Hentes fra XML eller terminens frist hvis feltet står tomt.':
    'Optional. Read from the XML or defaulted to the period deadline if left blank.',
  'Forhåndsvis XML mot regnskapet': 'Preview XML against ledger',
  'Merk termin som sendt fra annet program': 'Mark period as filed from another program',
  'Skatteetaten (innsendingsstatus)': 'Skatteetaten (submission status)',
  'Skatteetaten (mva-melding)': 'Skatteetaten (VAT return)',
  'Altinn Dialogporten': 'Altinn Dialogporten',
  'Allerede lukket i Myntos': 'Already closed in Myntos',
  'Klar for merking': 'Ready to mark',
  'Ikke levert i Altinn': 'Not submitted in Altinn',
  'Ikke utløpt': 'Not ended yet',
  'Altinn-status': 'Altinn status',
  'Beløp i Altinn': 'Amount in Altinn',
  'Beløp i Myntos': 'Amount in Myntos',
  'Mva-kode': 'VAT code',
  'Grunnlag i XML': 'Basis in XML',
  'Mva i XML': 'VAT in XML',
  'Mva i Myntos': 'VAT in Myntos',
  Avvik: 'Difference',
  'Ikke hentet': 'Not fetched',
  'Merket nå': 'Marked now',
  'Avvik mot Myntos': 'Discrepancy vs. Myntos',
  'Velg en XML-fil (.xml) fra Altinn først.': 'Choose an XML file (.xml) from Altinn first.',
  'Leser og sammenligner XML-filen mot regnskapet …':
    'Reading and comparing the XML file against the ledger …',
  'Merker terminen som sendt fra annet program …':
    'Marking the period as filed from another program …',
  'Terminen er merket som sendt fra et annet program med beløpet fra XML-filen.':
    'The period has been marked as filed from another program with the amount from the XML file.',
  'Klarte ikke å sjekke leverte terminer i Altinn.':
    'Could not check submitted VAT periods in Altinn.',
  'Klarte ikke å merke terminene fra Altinn.': 'Could not mark the VAT periods from Altinn.',
  'Klarte ikke å lese mva-meldingen fra XML.': 'Could not read the VAT return from XML.',
  'Klarte ikke å merke terminen fra XML.': 'Could not mark the VAT period from XML.',
  'Ingen mva-linjer i meldingen eller regnskapet for denne terminen.':
    'No VAT lines in the return or the ledger for this period.',
  'Beløpene stemmer overens.': 'The amounts match.',
  Stemmer: 'Matches',
  'Allerede sendt fra Myntos': 'Already filed from Myntos',
  'Allerede merket som annet program': 'Already marked as another program',
  'Ingen automatisk Altinn- eller Skatteetaten-kilde for MVA-synkronisering er aktivert i denne installasjonen (eller selskapet mangler godkjent Altinn-systembruker). Du kan laste opp en tidligere mva-melding (XML) fra Altinn under for å sammenligne mot regnskapet og merke terminen.':
    'No automatic Altinn or Skatteetaten source for VAT sync is enabled in this installation (or the company lacks an approved Altinn system user). You can upload a previous VAT return (XML) from Altinn below to compare against the ledger and mark the period.',
  'Ingen automatisk Altinn- eller Skatteetaten-kilde for MVA-synkronisering er tilgjengelig for dette selskapet ennå (krever Maskinporten-tilgang eller godkjent Altinn-systembruker). Du kan laste opp en tidligere mva-melding (XML) fra Altinn rett ved siden av for å sammenligne mot regnskapet og merke terminen.':
    'No automatic Altinn or Skatteetaten source for VAT sync is available for this company yet (requires Maskinporten access or an approved Altinn system user). You can upload a previous VAT return (XML) from Altinn right alongside to compare against the ledger and mark the period.',
  'Skatteetatens API for innsendingsstatus svarte ikke.':
    'Skatteetaten’s submission status API did not respond.',
  'Altinn Dialogporten svarte ikke akkurat nå.':
    'Altinn Dialogporten did not respond right now.',
  'Klarte ikke å hente innsendte beløp fra Skatteetaten MVA-melding.':
    'Could not fetch submitted amounts from the Skatteetaten VAT return API.',

  // =========================================================================
  // /mva-justeringer/: VAT withdrawals & adjustments
  // =========================================================================
  'Uttak og justering | Myntos': 'VAT withdrawals & adjustments | Myntos',
  '· Uttak og justering': '· Withdrawals & adjustments',
  'Før uttak, tap på krav og mva-justeringer som ikke går via banken. Føringene kommer med i meldingen for perioden datoen tilhører.':
    'Record withdrawals, bad debt write-offs, and VAT adjustments that do not pass through the bank. Entries are included in the VAT return for the period matching the date.',
  'Før uttak, tap på krav, mva-justeringer, terminflytting og ompostering til mva-kode 6 uten at penger går via banken. Føringene kommer med i meldingen for perioden datoen tilhører.':
    'Record withdrawals, bad debt write-offs, VAT adjustments, termin transfers, and code-6 reclassifications that do not pass through the bank. Entries are included in the VAT return for the period matching the date.',
  'Omsetning før mva-registrering og etterfakturert mva':
    'Pre-registration turnover and retroactive VAT invoicing',
  'Omsetning før registreringsgrensen (50 000 kr):':
    'Turnover before the registration threshold (50,000 NOK):',
  'I første mva-termin kan fakturaer fra før registreringsdatoen føres direkte med mva-kode 6. Har du allerede bokført dem på konto 3100 uten mva-kode, bruker du «Rapporter omsetning på mva-kode 6» lenger ned på siden. Det rapporterer grunnlaget på kode 6 uten å dobbeltføre salgsinntektene.':
    'In the first VAT termin, invoices dated before the registration date can be posted directly with VAT code 6. If you have already booked them on account 3100 without a VAT code, use "Report turnover under VAT code 6" below. This reports the basis under code 6 without double-counting sales revenue.',
  'Etterfakturert mva og termin:': 'Retroactively invoiced VAT and termin:',
  'Som hovedregel rapporteres etterfakturert mva i terminen etterfakturaen utstedes (mval § 15-9). Skal mva-en likevel flyttes til en annen termin, bruker du «Flytt mva mellom terminer» under. Legg gjerne ved en kort merknad til Skatteetaten når du kontrollerer meldingen på':
    'As a general rule, retroactively invoiced VAT is reported in the termin the supplemental invoice is issued (VAT Act § 15-9). If the VAT still needs to be moved to another termin, use "Move VAT between termins" below and add a brief note to Skatteetaten when checking the return on',
  'Flytt mva mellom terminer': 'Move VAT between termins',
  'Flytt rapportert grunnlag og mva fra en termin til en annen (for eksempel ved etterfakturert mva). Salgs- eller kostnadskontoen går i null i begge terminer, mens mellomregning på konto 2990 utlignes over paret slik at begge terminer stemmer mot mva-kontoene.':
    'Move reported basis and VAT from one termin to another (for example for retroactively invoiced VAT). The revenue or expense account nets to zero in both termins, while clearing account 2990 balances across the pair so both termins reconcile with the VAT accounts.',
  'Fra dato (terminen mva flyttes ut av)': 'From date (termin to move VAT out of)',
  'Til dato (terminen mva flyttes inn i)': 'To date (termin to move VAT into)',
  'Grunnlag eks. mva': 'Basis excl. VAT',
  Grunnlagskonto: 'Basis account',
  'Valgfri. Standardkonto for valgt mva-kode brukes hvis feltet står tomt.':
    'Optional. The default account for the selected VAT code is used if left blank.',
  'Begrunnelse / tekst': 'Reason / description',
  'Etterfakturert mva flyttet til riktig termin':
    'Retroactively invoiced VAT moved to the correct termin',
  Terminflyttinger: 'Termin transfers',
  'Fra termin': 'From termin',
  'Til termin': 'To termin',
  Reversert: 'Reversed',
  'Rapporter omsetning på mva-kode 6': 'Report turnover under VAT code 6',
  'Har du bokført tidligere fakturaer før mva-registrering på konto 3100 uten mva-kode? Denne føringen rapporterer beløpet under mva-kode 6 (omsetning utenfor merverdiavgiftsloven) i valgt termin uten å dobbeltføre salgsinntektene (Debet 3100 uten kode / Kredit 3100 med kode 6).':
    'Have you booked pre-registration invoices on account 3100 without a VAT code? This entry reports the amount under VAT code 6 (turnover outside the VAT Act) in the chosen termin without double-counting sales revenue (Debit 3100 without code / Credit 3100 with code 6).',
  'Dato (i første mva-termin)': 'Date (in the first VAT termin)',
  'Beløp uten mva': 'Amount excl. VAT',
  Salgskonto: 'Sales account',
  'Standard er 3100.': 'Default is 3100.',
  'Omsetning før mva-registrering (mva-kode 6)': 'Pre-registration turnover (VAT code 6)',
  'Rapporter på mva-kode 6': 'Report under VAT code 6',
  'Omposteringer til mva-kode 6': 'VAT code 6 reclassifications',
  'Henter mva-justeringer …': 'Loading VAT adjustments …',
  'Før en mva-justering': 'Record a VAT adjustment',
  'Uttak: varer eller tjenester tatt ut av virksomheten':
    'Withdrawal: goods or services taken out of the business',
  'Tap på krav: en kunde som aldri betalte':
    'Bad debt: a customer who never paid',
  'Justering for kapitalvare': 'Capital goods adjustment',
  'Tilbakeføring for personbil eller fast eiendom':
    'Clawback for passenger car or real property',
  'Fradrag tilbakeføres (du skylder)': 'Deduction clawed back (you owe)',
  'Mer fradrag (til gode)': 'Additional deduction (refundable)',
  Motkonto: 'Contra account',
  'Kontonummeret fra': 'Account number from',
  Før: 'Post',
  'Ingenting ført for året.': 'Nothing recorded for this year.',

  // Dynamic strings for /mva-justeringer/
  Uttak: 'Withdrawal',
  'Tap på krav': 'Bad debt',
  Justering: 'Adjustment',
  Tilbakeføring: 'Clawback',
  'Verdi uten mva': 'Value excl. VAT',
  'Det varen eller tjenesten ville kostet om den var solgt. Mvaen regnes ut og legges til.':
    'What the goods or service would have cost if sold. VAT is calculated and added.',
  'Kravet som er tapt, med mva': 'Lost receivable, incl. VAT',
  'Beløpet kunden skyldte. Mvaen som lå i det, trekkes fra igjen.':
    'The amount the customer owed. The VAT included in it is reclaimed.',
  'Mva-beløpet': 'VAT amount',
  'Selve justeringsbeløpet, uten grunnlag.':
    'The adjustment VAT amount itself, without a net basis.',
  'Fradraget som skal betales tilbake.': 'The deduction to be repaid.',
  'Uttak skattlegges som om det var solgt. Motkontoen er privatkontoen når eieren tok det, eller kostnadskontoen når det var en gave.':
    'Withdrawals are taxed as if sold. Use the drawings account when taken by the owner, or an expense account when given as a gift.',
  'Uttak skattlegges som om det var solgt. Motkontoen er privatkontoen når eieren tok det,':
    'Withdrawals are taxed as if sold. Use the drawings account when taken by the owner,',
  'eller kostnadskontoen når det var en gave.':
    'or an expense account when given as a gift.',
  'Når et krav er endelig tapt, får du tilbake mvaen du betalte på salget. Velg koden etter satsen salget hadde.':
    'When a receivable is finally lost, you reclaim the VAT paid on the sale. Choose the code matching the original sale rate.',
  'Når et krav er endelig tapt, får du tilbake mvaen du betalte på salget. Velg koden etter':
    'When a receivable is finally lost, you reclaim the VAT paid on the sale. Choose the code matching',
  'satsen salget hadde.': 'the original sale rate.',
  'Den årlige justeringen av fradraget på en kapitalvare når bruken har endret seg (merverdiavgiftsloven kapittel 9).':
    'The annual adjustment of input VAT on a capital good when its use has changed (VAT Act Chapter 9).',
  'Den årlige justeringen av fradraget på en kapitalvare når bruken har endret seg':
    'The annual adjustment of input VAT on a capital good when its use has changed',
  '(merverdiavgiftsloven kapittel 9).': '(VAT Act Chapter 9).',
  'Fradraget på en personbil eller en fast eiendom som skal tilbakeføres i sin helhet.':
    'The deduction on a passenger car or real property to be clawed back in full.',
  'Ble ikke ført.': 'Could not be posted.',
  'Ble ikke reversert.': 'Could not be reversed.',
  'Reversering:': 'Reversal:',
  'Vi fikk ikke hentet føringene.': 'Could not load entries.',

  // =========================================================================
  // /private-uttak/: Private farm withdrawals
  // =========================================================================
  'Private uttak | Myntos': 'Private withdrawals | Myntos',
  'Registrer varer og produkter husholdningen tar ut fra gården, så beregner Myntos verdi og mva etter takseringsreglene.':
    'Record produce and goods taken from the farm for household use, and Myntos calculates value and VAT under the tax valuation rules.',
  'Henter private uttak …': 'Loading private withdrawals …',
  'Private uttak av gårdens produkter hører til landbrukstillegget. Slå det på under':
    'Private withdrawals of farm produce are part of the agriculture add-on. Enable it under',
  ', i kortet «Landbruk». Andre uttak med mva fører du under':
    ', in the "Agriculture" card. Record other withdrawals with VAT under',
  'Mva-justeringer': 'VAT adjustments',
  'Førte uttak': 'Recorded withdrawals',
  'Rett uttakene': 'Correct withdrawals',
  'Trekk dem tilbake': 'Withdraw them',
  'En ført liste endres ikke. Retting reverserer bilaget og fører den nye listen i samme operasjon.':
    'A posted list is never overwritten. Correcting reverses the voucher and posts the new list in the same operation.',
  'Uttak i året': 'Withdrawals for the year',
  'Dato for bilaget': 'Voucher date',
  'Normalt 31. desember. Datoen avgjør hvilken mva-termin uttaket kommer med i.':
    'Usually 31 December. The date determines which VAT period includes the withdrawal.',
  'Melk og poteter regnes per husstandsmedlem i året: skriv 0,5 for den som er over 70 år, og for poteter også for barn under 10. Ved regnes i løse kubikkmeter. Kjøtt, egg og annet uten norm føres med det det ville kostet å kjøpe, i «Verdi per enhet».':
    'Milk and potatoes are counted per household member per year: enter 0.5 for anyone over 70, and for potatoes also for children under 10. Firewood is counted in loose cubic metres. Meat, eggs, and other items without a standard rate are entered at replacement purchase cost in "Value per unit".',
  'Før uttakene': 'Post withdrawals',

  // Dynamic strings for /private-uttak/
  'Produkter uten norm, som kjøtt og egg, kan føres nå.':
    'Products without a standard rate, such as meat and eggs, can be recorded now.',
  'Trekke tilbake de private uttakene? Bilaget reverseres og blir stående i regnskapet.':
    'Withdraw these private withdrawals? The voucher will be reversed and remain in the ledger.',
  'Uttakene er trukket tilbake, og bilaget er reversert.':
    'The withdrawals have been withdrawn and the voucher reversed.',
  'Rettet liste': 'Corrected list',
  'Vi fikk ikke ført uttakene.': 'Could not post withdrawals.',
  'Vi fikk ikke hentet uttakene.': 'Could not load withdrawals.',
  'Vi fikk ikke kontrollert uttakene.': 'Could not validate withdrawals.',
  'Vi fikk ikke trukket tilbake uttakene.': 'Could not withdraw the entries.',
  'Fritatt (primærnæring, årlig melding)':
    'Exempt (primary industry, annual return)',
  Avgiftspliktig: 'Taxable',
  'Ikke mva-registrert': 'Not VAT-registered',

  // =========================================================================
  // /saft/: SAF-T Financial export
  // =========================================================================
  'SAF-T | Myntos': 'SAF-T Financial | Myntos',
  'Kontroller og last ned SAF-T Financial (XML) og komplett dokumentarkiv til bokettersyn eller flytting.':
    'Validate and download SAF-T Financial (XML) and a complete document archive for tax audits or migration.',
  'Når trenger jeg SAF-T?': 'When do I need SAF-T?',
  'SAF-T sendes ikke inn fast, men lastes ned når Skatteetaten ber om det (legges ved skjema RF-1363 i Altinn). Hvilken post hver konto havner i, velges i':
    'SAF-T is not submitted on a fixed schedule, but downloaded when requested by Skatteetaten (attached to form RF-1363 in Altinn). The mapping for each account is chosen in',
  'Kontrollerer SAF-T-grunnlaget …': 'Validating SAF-T data …',
  'Bilag i året': 'Vouchers in the year',
  'Sum debet og kredit': 'Total debit and credit',
  Versjon: 'Version',
  'Kontrollen fant ingenting å utsette på året.':
    'Validation found no issues for this year.',
  'Last ned SAF-T-filen': 'Download SAF-T file',
  'Last ned Excel-arbeidsbok (.xlsx)': 'Download Excel workbook (.xlsx)',
  'Filen lages ikke før feilene over er rettet. Den ville passert skjemakontrollen i Altinn og blitt avvist av revisor, og da er det bedre at den ikke finnes.':
    'The file will not be generated until the errors above are fixed. It would pass schema validation in Altinn only to be rejected by an auditor, so it is better not to produce it.',
  'Komplett eksport': 'Complete export',
  'Last ned hele regnskapet som en samlet ZIP-fil: SAF-T-filer (inkludert eiere fra aksjeeierboken) og en samlet Excel-arbeidsbok (':
    'Download the entire accounting archive as a single ZIP file: SAF-T files (including owners from the shareholder register) and a consolidated Excel workbook (',
  ') for hvert regnskapsår, alle arkiverte bilag, utstedte fakturaer og kreditnotaer (PDF og EHF), importerte kontoutskrifter, arkiverte innleveringer (mva-melding, skattemelding, RF-1086 og årsregnskap), mottatte dokumenter og dokumenter fra tidligere regnskapsprogram. Arkivet inneholder en':
    ') for each financial year, all archived vouchers, issued invoices and credit notes (PDF and EHF), imported bank statements, archived filings (VAT return, tax return, RF-1086, and annual accounts), received documents, and documents from previous accounting software. The archive includes a',
  'med filoversikt og SHA-256-sjekksummer.':
    'with a file inventory and SHA-256 checksums.',
  'Inneholder personopplysninger om kunder, leverandører og bilag. Oppbevar filen trygt og del den bare med dem som skal ha den.':
    'Contains personal data about customers, suppliers, and vouchers. Store the file securely and share it only with authorised recipients.',
  'Melding til Skatteetaten (§ 7-5)': 'Notification to Skatteetaten (§ 7-5)',
  'Bokføringsforskriften § 7-5 tillater oppbevaring av elektronisk regnskapsmateriale i EØS uten søknad om dispensasjon, mot skriftlig melding til skattekontoret. Myntos fyller ut brevet for dette selskapet med opplysninger om lagringen i EØS og hvordan materialet hentes ut i Norge.':
    'Section 7-5 of the Norwegian Bookkeeping Regulation permits storing electronic accounting records within the EEA without applying for exemption, subject to written notice to the tax office. Myntos pre-fills the letter for this company with details of the EEA storage and how records are retrieved in Norway.',
  'Last ned brev (PDF)': 'Download letter (PDF)',
  'Last ned som tekst (.txt)': 'Download as text (.txt)',
  'Fyll inn sted, dato og signatur, og send brevet til Skatteetaten selv. Myntos sender det ikke for deg.':
    'Fill in place, date, and signature, and send the letter to Skatteetaten yourself. Myntos does not submit it on your behalf.',
  'Vi fikk ikke kontrollert året.': 'Could not validate the year.',

  // =========================================================================
  // /skattemelding/: Tax return & business specification
  // =========================================================================
  'Lag, valider og send skattemeldingen med næringsspesifikasjon direkte til Skatteetaten.':
    'Build, validate, and submit your tax return with business specification directly to Skatteetaten.',
  'Slik lages og sendes skattemeldingen':
    'How the tax return is prepared and submitted',
  'Skattemeldingen bygges fra det avsluttede regnskapet, saldogruppene i anleggsregisteret og formuesverdier. Skatteetaten kontrollerer den og regner ut skatten før noe sendes, og ingenting leveres før du bekrefter resultatet.':
    'The tax return is built from your closed books, the depreciation groups in the fixed asset register, and wealth tax values. Skatteetaten validates it and calculates the tax before anything is submitted, and nothing is filed until you confirm the result.',
  'Henter skattemeldingen …': 'Loading tax return …',
  'Se regnskapsår under Årsavslutning':
    'View financial years under Year-end closing',
  Forhåndsfastsetting: 'Advance tax assessment',
  'Skatteetaten skal ha skattemeldingen for året selskapet oppløses i før selskapet slettes (skatteforvaltningsloven § 8-2). Første gang du kontrollerer, ber Myntos Skatteetaten gjøre den klar, og det kan ta et minutt.':
    'Skatteetaten requires the tax return for the dissolution year before the company is deregistered (Tax Administration Act § 8-2). On the first validation, Myntos asks Skatteetaten to prepare it, which may take a minute.',
  'Lagt til': 'Added back',
  'Trukket fra': 'Deducted',
  'Skattemessig resultat': 'Taxable income',
  'Slik regner Skatteetaten ut resultatet av tallene som sendes: skattekostnaden i regnskapet legges til igjen, fordi den ikke er fradragsberettiget. Skatten selv regner Skatteetaten ut i kontrollen.':
    'How Skatteetaten computes taxable income from the submitted figures: the accounting tax expense is added back because it is not tax-deductible. Skatteetaten calculates the actual tax during validation.',
  'Beregnet personinntekt': 'Calculated personal income',
  Skjermingsgrunnlag: 'Shielding basis',
  Gjennomsnitt: 'Average',
  'Regnet ut etter skatteloven § 12-10 flg. fra driftsmidler, varelager, kundefordringer, leverandørgjeld og foretaksgjeld i balansen. Myntos sender bare grunnlaget og satsene; Skatteetaten regner selv ut skjermingsfradraget og den endelige personinntekten.':
    'Calculated under Tax Act § 12-10 et seq. from fixed assets, inventory, trade receivables, trade payables, and business debt on the balance sheet. Myntos only submits the basis and rates; Skatteetaten calculates the shielding deduction and final personal income.',
  'Kortene følger med i næringsspesifikasjonen og den personlige skattemeldingen ved kontroll og innsending.':
    'These schedules are included in the business specification and personal tax return during validation and submission.',
  'Rediger jordbrukskonto, tømmerkonto og jordbruksfradrag':
    'Edit farming account, forestry account, and agricultural allowance',
  'Fritaksmetoden (eide verdipapirer)':
    'Participation exemption (owned securities)',
  'Beregnet automatisk fra verdipapirer merket med fritaksmetoden under':
    'Calculated automatically from securities marked under the participation exemption in',
  '(skatteloven § 2-38).': '(Norwegian Tax Act § 2-38).',
  Formue: 'Wealth',
  'Driftsmidler med verdsettingsrabatt': 'Operating assets with valuation discount',
  'Andre eiendeler': 'Other assets',
  'Registrerte skattemessige formuesverdier': 'Registered tax wealth values',
  Eiendel: 'Asset',
  'Verdiene i balansen per': 'Balance sheet values as of',
  '31. desember': '31 December',
  ', i hele kroner. Fast eiendom og aksjer registreres med skattemessig formuesverdi under':
    ', in whole NOK. Real property and shares are registered with their tax wealth value under',
  Næringsspesifikasjonen: 'Business specification (næringsspesifikasjon)',
  'Hver konto står på posten den har under':
    'Each account is mapped to the line item assigned under',
  '. Beløpene er slik de sendes: inntekter, gjeld og egenkapital som positive tall.':
    '. Amounts are shown as submitted: revenue, liabilities, and equity as positive figures.',
  'Ingen poster: det er ikke ført noe i året.':
    'No line items: nothing has been posted for this year.',
  Saldoavskrivninger: 'Declining-balance depreciation',
  'Utgående saldo': 'Closing balance',
  '. Skatteetaten får satsen, og regner avskrivningen ut av grunnlaget selv.':
    '. Skatteetaten receives the rate and calculates the depreciation from the basis itself.',
  'Lineært avskrevne anleggsmidler': 'Straight-line depreciated fixed assets',
  Anleggsmiddel: 'Fixed asset',
  'Utgående verdi': 'Closing value',
  'Ikke-avskrivbare anleggsmidler': 'Non-depreciable fixed assets',
  'Vedlegg til skattemeldingen (PDF)': 'Tax return attachments (PDF)',
  'Last opp eventuelle PDF-vedlegg som skal følge med ved innsending i Altinn (':
    'Upload any PDF attachments to include with the Altinn submission (',
  '). Filnavn renses og gjøres unike automatisk.':
    '). Filenames are sanitised and deduplicated automatically.',
  'Ingen PDF-vedlegg er lagt ved for dette året.':
    'No PDF attachments have been added for this year.',
  'Last opp PDF-vedlegg': 'Upload PDF attachment',
  'Kontroll og innsending': 'Validation and submission',
  'Rett det som står øverst på siden. Da kan skattemeldingen kontrolleres.':
    'Fix the issues listed at the top of the page. Then the tax return can be validated.',
  'Det er den som kan føre i regnskapet, som kontrollerer og sender skattemeldingen.':
    'Anyone with bookkeeping write access can validate and submit the tax return.',
  'Innsending av skattemeldingen er ikke satt opp her. Næringsspesifikasjonen må sendes fra et regnskapsprogram, ikke fra Skatteetatens egne sider.':
    'Tax return submission is not configured here. The business specification must be submitted from accounting software, not directly on Skatteetaten’s website.',
  'Skal selskapet rapportere opplysninger om ytelser mellom selskap og personlig aksjonær, deltaker eller nærstående til denne?':
    'Must the company report transactions or benefits between the company and a personal shareholder, partner, or related party?',
  'Spørsmålet i skattemeldingen, med Skatteetatens ord. Ytelser er for eksempel lån, lønn, leie eller gaver mellom selskapet og en aksjonær som er en person, eller noen som står vedkommende nær. Myntos kan ikke se det i regnskapet, så det er bare du som kan svare.':
    'The official question from the tax return, as worded by Skatteetaten. Benefits include loans, salary, rent, or gifts between the company and an individual shareholder or someone closely related to them. Myntos cannot determine this from the ledger, so only you can answer.',
  'For enkeltpersonforetak hentes og kontrolleres skattemeldingen på ditt fødselsnummer fra ID-porten. Alle private poster (lønn, bank, lån og fradrag) beholdes urørt.':
    'For sole proprietorships, the tax return is fetched and validated under your national ID from ID-porten. All personal items (salary, bank accounts, loans, and deductions) remain untouched.',
  Næringstype: 'Business type',
  Næringsbeskrivelse: 'Business description',
  'Kommunenummer (4 sifre)': 'Municipality number (4 digits)',
  'Hentes fra Enhetsregisteret når selskapet er oppdatert.':
    'Fetched from Enhetsregisteret when the company details are refreshed.',
  'Måneder drevet i året': 'Months operated during the year',
  'Innehavers andel (%)': 'Owner share (%)',
  'Normalt 100. Lavere ved fordeling med ektefelle.':
    'Normally 100. Lower if splitting income with a spouse.',
  'Hvordan vil du levere?': 'How would you like to submit?',
  'Send inn næringsdelen og fullfør på skatteetaten.no (anbefalt)':
    'Submit the business section and finalise on skatteetaten.no (recommended)',
  'Næringsspesifikasjonen overføres til din personlige skattemelding. Du åpner skatteetaten.no etterpå, ser over private poster og trykker «Lever».':
    'The business specification is transferred to your personal tax return. You then open skatteetaten.no, review your personal items, and click "Submit".',
  'Send inn komplett personlig skattemelding direkte':
    'Submit complete personal tax return directly',
  'Leverer hele din personlige skattemelding med en gang, med de forhåndsutfylte private postene slik de står hos Skatteetaten nå.':
    'Submits your entire personal tax return immediately, using the pre-filled personal items currently on file with Skatteetaten.',
  'Utbetalt til aksjonærene ved oppløsningen':
    'Paid out to shareholders upon dissolution',
  'Det aksjonærene fikk utbetalt til sammen da selskapet ble oppløst, i hele kroner (likvidasjonsvederlag). Forslaget er det regnskapet viser: egenkapitalen som ble betalt ut utover årets resultat. Fikk de ingenting, skriv 0.':
    'Total amount paid out to shareholders when the company was dissolved, in whole NOK (liquidation proceeds). The suggested figure is taken from the books: equity paid out beyond net profit for the year. Enter 0 if nothing was paid out.',
  'Hadde selskapet revisor?': 'Did the company have an auditor?',
  'Enhetsregisteret viser ikke lenger rollene i et slettet selskap. Hadde selskapet revisor, må revisoren bekrefte næringsspesifikasjonen etter at du har sendt.':
    'Enhetsregisteret no longer displays roles for a deregistered company. If the company had an auditor, the auditor must sign off on the business specification after you submit.',
  'Kontrollen sender ingenting inn. Du ser svaret og skatten Skatteetaten regner ut før du bestemmer deg.':
    'Validation does not submit anything. You see the response and the tax calculated by Skatteetaten before deciding.',
  'Kontroll pågår hos Skatteetaten': 'Validation in progress at Skatteetaten',
  'Kontrollerer hos Skatteetaten …': 'Validating with Skatteetaten …',
  'Sjekk status nå': 'Check status now',
  'Revisoren må bekrefte næringsspesifikasjonen i Skatteetatens løsning etter at du har sendt. Skatteetaten behandler skattemeldingen først da.':
    'The auditor must confirm the business specification in Skatteetaten’s portal after you submit. Skatteetaten will only process the tax return once confirmed.',
  'Send inn skattemeldingen': 'Submit tax return',
  'Regnskapet for året er endret etter kontrollen. Kontroller skattemeldingen på nytt før den sendes.':
    'The books for this year have changed since validation. Re-validate the tax return before submitting.',
  'Fullfør på skatteetaten.no': 'Finalise on skatteetaten.no',
  'Åpne skattemeldingen på skatteetaten.no':
    'Open the tax return on skatteetaten.no',
  'Skattemeldinger for året': 'Tax returns for the year',
  'Altinn-systembruker': 'Altinn system user',
  'Kontroll og henting av fjoråret går automatisk via godkjent systembruker. Selve innsendingen krever fortsatt ID-porten.':
    'Validation and prior-year lookup run automatically via the approved system user. Final submission still requires ID-porten.',
  'Du logger inn med ID-porten først, og kontrollen fortsetter automatisk når du er tilbake.':
    'You will sign in with ID-porten first, and validation will continue automatically once you return.',
  'Kontrollerer skattemeldingen hos Skatteetaten via systembruker …':
    'Validating the tax return with Skatteetaten via system user …',
  'Du logger inn med ID-porten når du trykker «Send inn skattemeldingen», og innsendingen fullføres automatisk når du er tilbake.':
    'You will sign in with ID-porten when you click "Submit tax return", and submission will complete automatically once you return.',
  'Henter svar fra Skatteetaten …': 'Fetching response from Skatteetaten …',
  'Skattemeldingen er sendt. Svaret fra Skatteetaten hentes automatisk.':
    'The tax return has been submitted. The response from Skatteetaten is being fetched automatically.',
  'Skattemeldingen venter nå på at revisoren bekrefter den i Skatteetatens løsning.':
    'The tax return is now waiting for the auditor to confirm it in Skatteetaten’s portal.',
  'Status for skattemeldingen er oppdatert.': 'Tax return status has been updated.',
  'Skatteetaten har ikke svart ennå. Bruk «Hent svar fra Skatteetaten» igjen om litt.':
    'Skatteetaten has not responded yet. Click "Fetch response from Skatteetaten" again in a moment.',
  'Du er logget inn, men skattemeldingen ble ikke sendt: den står ikke lenger klar. Kontroller året på nytt.':
    'You are signed in, but the tax return was not submitted because it is no longer ready. Please validate the year again.',

  // Dynamic strings for /skattemelding/
  'Ber Skatteetaten gjøre klar skattemeldingen og sender den til kontroll. Det kan ta et halvt minutt …':
    'Asking Skatteetaten to prepare the tax return and sending it for validation. This may take about 30 seconds …',
  'Det er som det skal være: Myntos sender aldri det Skatteetaten regner ut.':
    'This is expected: Myntos never submits figures that Skatteetaten calculates itself.',
  'Henter din personlige skattemelding fra Skatteetaten og sender næringsspesifikasjonen til kontroll …':
    'Fetching your personal tax return from Skatteetaten and sending the business specification for validation …',
  'Henter skattemeldingen fra Skatteetaten og sender den til kontroll …':
    'Fetching the tax return from Skatteetaten and sending it for validation …',
  'Ikke aktivert for året': 'Not enabled for this year',
  'Innehavers andel må være et tall mellom 0 og 100.':
    'Owner share must be a number between 0 and 100.',
  'Inngående egenkapital': 'Opening equity',
  'Utgående egenkapital': 'Closing equity',
  'Klarte ikke å fjerne vedlegget.': 'Could not remove the attachment.',
  'Klarte ikke å laste opp PDF-vedlegget.': 'Could not upload the PDF attachment.',
  'Klarte ikke å sjekke status for kontrolljobben.':
    'Could not check validation job status.',
  'Kommunenummer må være 4 sifre (eller stå tomt).':
    'Municipality number must be 4 digits (or left blank).',
  'Lag, kontroller og send næringsdelen av skattemeldingen for enkeltpersonforetaket til Skatteetaten.':
    'Build, validate, and submit the business section of the sole proprietorship tax return to Skatteetaten.',
  'Lag, kontroller og send skattemeldingen med næringsspesifikasjon for aksjeselskapet til Skatteetaten.':
    'Build, validate, and submit the corporate tax return with business specification to Skatteetaten.',
  'Laster opp vedlegg …': 'Uploading attachment …',
  'Logg inn med ID-porten for å hente svaret':
    'Sign in with ID-porten to fetch the response',
  'Måneder drevet i året må være et helt tall mellom 1 og 12.':
    'Months operated must be a whole number between 1 and 12.',
  'Næringsspesifikasjonen (XML)': 'Business specification (XML)',
  'Skattemeldingen (XML)': 'Tax return (XML)',
  'Rentekostnad på foretaksgjeld': 'Interest expense on business debt',
  'Siden oppdaterer seg automatisk når svaret er klart.':
    'This page updates automatically when the response is ready.',
  'Skatteetaten har ikke svart ennå. Prøv igjen senere.':
    'Skatteetaten has not responded yet. Please try again later.',
  'Skattefritt utbytte (tilbakeført)': 'Tax-exempt dividend (reversed)',
  '3 % skattepliktig sjablonginntekt': '3% taxable standard inclusion',
  'Skattefri realisasjonsgevinst': 'Tax-exempt capital gain',
  'Ikke-fradragsberettiget realisasjonstap': 'Non-deductible capital loss',
  'Skattemeldingen er sendt. Nå må revisoren bekrefte den i Skatteetatens løsning.':
    'The tax return has been submitted. The auditor must now confirm it in Skatteetaten’s portal.',
  'Skattemeldingen venter fortsatt på at revisoren bekrefter den.':
    'The tax return is still awaiting auditor confirmation.',
  'Skjermingsgrunnlag før gjeld': 'Shielding basis before debt',
  'Skjermingsgrunnlag etter gjeld': 'Shielding basis after debt',
  'Kapitalinntekt trukket fra': 'Financial income deducted',
  'Kapitalkostnad lagt til': 'Financial expenses added back',
  'Skriv hva aksjonærene fikk utbetalt, i hele kroner. Fikk de ingenting, skriv 0.':
    'Enter what shareholders were paid out, in whole NOK. Enter 0 if nothing was paid out.',
  'Svar på om selskapet hadde revisor.':
    'Please answer whether the company had an auditor.',
  'Svar på spørsmålet først.': 'Please answer the question first.',
  'Jordbrukskonto (§ 14-82)': 'Farming account (§ 14-82)',
  'Tømmerkonto (§ 14-81)': 'Forestry account (§ 14-81)',
  'Estimert jordbruksfradrag (§ 8-1)': 'Estimated agricultural allowance (§ 8-1)',
  'Velg en PDF-fil først.': 'Select a PDF file first.',
  'Velg et annet inntektsår for å se skattemeldingen.':
    'Select another income year to view the tax return.',
  'Velg næringstype.': 'Select a business type.',
  'Vilkår ikke krysset av': 'Conditions not checked',
  'Åpne hos Skatteetaten': 'Open at Skatteetaten',
  'Asynkron kontroll hos Skatteetaten feilet.':
    'Asynchronous validation at Skatteetaten failed.',
  'Hent svar fra Skatteetaten': 'Fetch response from Skatteetaten',
  'Skatteetaten fant ingenting som stopper skattemeldingen.':
    'Skatteetaten found nothing preventing submission of the tax return.',
  'Skatteetaten ville avvist skattemeldingen':
    'Skatteetaten would reject the tax return',
  'Skattemeldingen er sendt, og svaret fra Skatteetaten er lagret.':
    'The tax return has been submitted and the response from Skatteetaten has been saved.',
  'Skattemeldingen er sendt. Svaret fra Skatteetaten kommer litt senere.':
    'The tax return has been submitted. The response from Skatteetaten will arrive shortly.',
  'Svaret fra Skatteetaten': 'Response from Skatteetaten',
  'Svaret fra Skatteetaten er lagret.': 'Response from Skatteetaten saved.',
  'Vedlegget er fjernet.': 'Attachment removed.',
  'Vi fikk ikke hentet skattemeldingen.': 'Could not load the tax return.',
  'Vi fikk ikke hentet svaret.': 'Could not fetch the response.',
  'som forhåndsfastsetting': 'as an advance assessment',
  'som næringsdel (fullføres på skatteetaten.no)':
    'as business section (finalised on skatteetaten.no)',
  'som komplett personlig skattemelding': 'as complete personal tax return',
  'Næringsdel (fullføres på skatteetaten.no)':
    'Business section (finalised on skatteetaten.no)',
  'Komplett skattemelding': 'Complete tax return',
  'Sendt, venter på svar': 'Submitted, awaiting response',
  'Sendt, venter på revisor': 'Submitted, awaiting auditor',
  Driftsinntekter: 'Operating revenue',
  Driftskostnader: 'Operating expenses',
  Finansinntekter: 'Financial income',
  Finanskostnader: 'Financial expenses',
  Skattekostnad: 'Tax expense',
  Anleggsmidler: 'Fixed assets',
  Omløpsmidler: 'Current assets',
  'Langsiktig gjeld': 'Long-term liabilities',
  'Kortsiktig gjeld': 'Current liabilities',
  'Skattemeldingen for et enkeltpersonforetak lages av regnskapet for et avsluttet år: næringsspesifikasjonen, beregnet personinntekt og næringsformue. Næringsdelen sendes til din personlige skattemelding på ditt fødselsnummer, uten å røre lønn, bank, lån eller private fradrag. Som standard leveres den klar til fullføring på skatteetaten.no.':
    'The tax return for a sole proprietorship is built from the books of a closed year: the business specification, calculated personal income, and business wealth. The business section is sent to your personal tax return under your national ID without touching salary, bank accounts, loans, or personal deductions. By default it is delivered ready to finalise on skatteetaten.no.',
  'Skattemeldingen for et aksjeselskap lages av regnskapet for et avsluttet år: resultatet og balansen post for post (næringsspesifikasjonen), saldoene fra anleggsregisteret og formuen. Skatteetaten kontrollerer den og regner ut skatten før noe sendes, og den sendes bare når du bekrefter det skattemessige resultatet du så.':
    'The tax return for a limited company is built from the books of a closed year: the income statement and balance sheet line by line (business specification), balances from the fixed asset register, and wealth values. Skatteetaten validates it and calculates the tax before anything is submitted, and it is only filed once you confirm the taxable income shown.',
  'Slik regner Skatteetaten ut næringsinntekten fra regnskapet. Skatten beregnes samlet i din personlige skattemelding i kontrollen.':
    'How Skatteetaten calculates business income from the books. Total tax is calculated together in your personal tax return during validation.',
  'Næringsformue og næringsgjeld som Skatteetaten overfører fra balansen (driftsmidler, varelager, kundefordringer, leverandørgjeld og skyldig mva). Bankinnskudd (1920), banklån (2220), fast eiendom og aksjer står i din personlige skattemelding. Eventuelle skattemessige formuesverdier kan registreres under':
    'Business assets and liabilities transferred by Skatteetaten from the balance sheet (fixed assets, inventory, trade receivables, trade payables, and VAT payable). Bank deposits (1920), bank loans (2220), real property, and shares appear in your personal tax return. Any tax wealth values can be registered under',
  'Åpne skattemeldingen på skatteetaten.no for å se over lønn, bank, lån og private fradrag, og trykk «Lever» der for å fullføre innleveringen.':
    'Open the tax return on skatteetaten.no to review salary, bank accounts, loans, and personal deductions, and click "Submit" there to complete filing.',

  // =========================================================================
  // /toll-og-mva/: Customs, proportional VAT, OSS/VOEC & fisheries
  // =========================================================================
  'Toll, forholdsmessig mva og fiskeri | Myntos':
    'Customs, proportional VAT & fisheries | Myntos',
  '· Toll, mva og fiskeri': '· Customs, VAT & fisheries',
  'Før innførselsmva fra Tolletaten (kode 81–85), fordel inngående mva ved delt virksomhet, hent ut kompensasjons-XML og OSS/VOEC-grunnlag, eller bokfør fiskerioppgjør med 11,11 % mva og mengder per driftsgren.':
    'Record import VAT from Norwegian Customs (codes 81–85), apportion input VAT for mixed operations, export VAT compensation XML and OSS/VOEC summaries, or post fisheries settlements with 11.11% VAT and branch quantities.',
  'Henter toll- og mva-verktøy …': 'Loading customs & VAT tools …',
  'Funksjoner for toll, mva og fiskeri': 'Customs, VAT & fisheries tools',
  'Tolldeklarasjon (81–85)': 'Customs declaration (81–85)',
  'Forholdsmessig mva-fradrag': 'Proportional VAT deduction',
  'Mva-kompensasjon, OSS/VOEC og driftsmidler':
    'VAT compensation, OSS/VOEC & fixed assets',
  'Fiskerioppgjør (11,11 %) og mengder': 'Fisheries settlement (11.11%) & quantities',
  'Registrer tolldeklarasjon': 'Register customs declaration',
  'Beregn innførselsmva (25 %, 15 % eller 0 %) etter merverdiavgiftsloven § 11-1 og bokfør til mva-meldingen.':
    'Calculate import VAT (25%, 15%, or 0%) under VAT Act § 11-1 and post to the VAT return.',
  Deklarasjonsnummer: 'Declaration number',
  'TOL-2026-001': 'e.g. TOL-2026-001',
  Deklarasjonsdato: 'Declaration date',
  'Utenlandsk leverandør': 'Foreign supplier',
  'Tollverdi (NOK)': 'Customs value (NOK)',
  'Frakt og toll (NOK)': 'Freight and duty (NOK)',
  '81: 25 % – Innførsel av varer, med fradragsrett':
    '81: 25% – Import of goods, deductible',
  '82: 25 % – Innførsel av varer, uten fradragsrett':
    '82: 25% – Import of goods, non-deductible',
  '83: 15 % – Innførsel av næringsmidler, med fradragsrett':
    '83: 15% – Import of foodstuffs, deductible',
  '84: 15 % – Innførsel av næringsmidler, uten fradragsrett':
    '84: 15% – Import of foodstuffs, non-deductible',
  '85: 0 % – Innførsel uten mva-beregning':
    '85: 0% – Import without VAT calculation',
  'Hent deklarasjonsoversikt fra Altinn (Tolletaten)':
    'Fetch declaration summary from Altinn (Norwegian Customs)',
  'Hent månedlige deklarasjonsoversikter (TVINN) direkte fra Tolletaten via Altinn. Importerte deklarasjoner lagres som registrerte og bokføres først når du trykker «Bokfør innførselsmva».':
    'Fetch monthly declaration summaries (TVINN) directly from Norwegian Customs via Altinn. Imported declarations are saved as registered and are only posted when you click "Post import VAT".',
  'Sett opp Altinn-tilkobling': 'Set up Altinn connection',
  'Gå til Innstillinger for selskapet': 'Go to Company settings',
  'Du har lesetilgang. Rollen din kan ikke hente eller importere tolldeklarasjoner.':
    'You have read-only access. Your role cannot fetch or import customs declarations.',
  'Overstyr årsvalget med et bestemt tidsrom (maks 366 dager per henting). La feltene stå tomme for å hente hele valgt år.':
    'Override the year selection with a specific date range (max 366 days per fetch). Leave the fields blank to fetch the entire selected year.',
  'Forhåndsvis fra Altinn': 'Preview from Altinn',
  'Hent og importer fra Altinn': 'Fetch and import from Altinn',
  'Importer fra Tolletaten (XML, CSV eller ZIP)':
    'Import from Tolletaten (XML, CSV, or ZIP)',
  'Last opp deklarasjonsoversikt i XML, CSV (semikolon eller komma) eller ZIP fra Altinn og Tolletaten. Utførselsdeklarasjoner hoppes over automatisk. Forhåndsvis først for å kontrollere kodene.':
    'Upload a declaration summary in XML, CSV (semicolon or comma), or ZIP from Altinn and Norwegian Customs. Export declarations are skipped automatically. Preview first to verify the codes.',
  'Tolletaten XML-, CSV- eller ZIP-fil': 'Tolletaten XML, CSV, or ZIP file',
  'Standard mva-kode': 'Default VAT code',
  'Forhåndsvis fil': 'Preview file',
  'Importer deklarasjoner': 'Import declarations',
  'Registrerte tolldeklarasjoner': 'Registered customs declarations',
  Deklarasjon: 'Declaration',
  Tollverdi: 'Customs value',
  Innførselsmva: 'Import VAT',
  'Ingen tolldeklarasjoner registrert for året.':
    'No customs declarations registered for this year.',
  'Forholdsmessig fradrag (mval. § 8-2)':
    'Proportional deduction (VAT Act § 8-2)',
  'For virksomheter med delt avgiftspliktig og avgiftsunntatt omsetning. Myntos deler fellesanskaffelsen i fradragsberettiget netto + mva og ikke fradragsberettiget kostnad i ett balansert bilag.':
    'For businesses with both taxable and VAT-exempt turnover. Myntos splits the shared purchase into deductible net + VAT and non-deductible expense in a single balanced voucher.',
  'Bruttobeløp (NOK)': 'Gross amount (NOK)',
  '25 % (kode 1)': '25% (code 1)',
  '15 % (kode 11)': '15% (code 11)',
  '12 % (kode 13)': '12% (code 13)',
  'Fradragsprosent (%)': 'Deductible percentage (%)',
  'Felles husleie eller drift': 'Shared rent or operating costs',
  'Kontroller før bokføring': 'Review before posting',
  'Mva-kompensasjon': 'VAT compensation',
  'Beregner kompensasjonsberettiget inngående mva og bygger strukturert XML for kompensasjonsmeldingen.':
    'Calculates eligible input VAT and generates structured XML for the VAT compensation claim.',
  '1. termin (jan–feb)': 'Period 1 (Jan–Feb)',
  '2. termin (mar–apr)': 'Period 2 (Mar–Apr)',
  '3. termin (mai–jun)': 'Period 3 (May–Jun)',
  '4. termin (jul–aug)': 'Period 4 (Jul–Aug)',
  '5. termin (sep–okt)': 'Period 5 (Sep–Oct)',
  '6. termin (nov–des)': 'Period 6 (Nov–Dec)',
  'Last ned kompensasjons-XML': 'Download compensation XML',
  'Bokført mva': 'Posted VAT',
  'Hele kroner': 'Whole NOK',
  'EU OSS og VOEC (B2C-salg)': 'EU OSS and VOEC (B2C sales)',
  'Samler utstedte forbrukerfakturaer og kreditnotaer per kjøperland og skiller mellom norsk VOEC og EU OSS.':
    'Aggregates issued consumer invoices and credit notes by buyer country and separates Norwegian VOEC from EU OSS.',
  Kvartal: 'Quarter',
  '1. kvartal': 'Q1',
  '2. kvartal': 'Q2',
  '3. kvartal': 'Q3',
  '4. kvartal': 'Q4',
  'Last ned OSS/VOEC-CSV': 'Download OSS/VOEC CSV',
  'Netto NOK': 'Net NOK',
  'Mva NOK': 'VAT NOK',
  'Brutto NOK': 'Gross NOK',
  'Driftsmidler per næring og kommune':
    'Fixed assets by industry and municipality',
  'Knytt driftsmidler fra': 'Link fixed assets from',
  anleggsregisteret: 'the fixed asset register',
  'til næringskode og 4-sifret kommunenummer for fordeling av saldo og formuesgrunnlag.':
    'to an industry code and 4-digit municipality number to allocate depreciation balances and wealth tax bases.',
  'Driftsmiddel-ID': 'Fixed asset ID',
  'F.eks. 1': 'E.g. 1',
  Næringskode: 'Industry code',
  Næringsnavn: 'Industry name',
  Melkeproduksjon: 'e.g. Dairy farming',
  Kommunenavn: 'Municipality name',
  'Lagre tilknytning': 'Save mapping',
  Næring: 'Industry',
  Kommune: 'Municipality',
  'Netto grunnlag': 'Net basis',
  'Estimert utgående saldo': 'Estimated closing balance',
  'Fiskerioppgjør (råfisklag og sildelaget)':
    'Fisheries settlement (fish sales organisations)',
  'Bokfør sluttseddel med 11,11 % utgående mva (kode 32, merverdiavgiftsloven § 5-5), lagavgift, produktavgift, mannskapslott og eventuell fangstmengde i kg.':
    'Post a landing note (sluttseddel) with 11.11% output VAT (code 32, VAT Act § 5-5), sales org fee, product levy, crew share, and optional catch weight in kg.',
  'Salgslag / kjøper': 'Sales organisation / buyer',
  'Norges Råfisklag': 'e.g. Norges Råfisklag',
  Sluttseddelnummer: 'Landing note number',
  'SS-2026-001': 'e.g. SS-2026-001',
  'Fangstverdi eks. mva (NOK)': 'Catch value excl. VAT (NOK)',
  '32: 11,11 % – Salg av fisk og marine ressurser':
    '32: 11.11% – Sale of fish and marine resources',
  '0: 0 % – Ikke mva-registrert': '0: 0% – Not VAT-registered',
  Inntektskonto: 'Revenue account',
  'Fangstmengde i kg (valgfritt)': 'Catch quantity in kg (optional)',
  'Art / beskrivelse': 'Species / description',
  'Skrei / Torsk': 'e.g. Cod / Skrei',
  'Trekk i oppgjøret (lagavgift, produktavgift, lott)':
    'Settlement deductions (sales org fee, product levy, crew share)',
  'Legg til trekk': 'Add deduction',
  'Forhåndsvis oppgjør': 'Preview settlement',
  'Kontroller fiskerioppgjør før bokføring':
    'Review fisheries settlement before posting',
  'Bokfør fiskerioppgjør': 'Post fisheries settlement',
  'Driftsgren-mengder': 'Branch quantities',
  'Registrer fysiske mengder (liter, kg, stk, dyr, m3, dekar, timer) på bokførte bilag og se samlet volum per driftsgren.':
    'Record physical quantities (litres, kg, pcs, animals, m³, decares, hours) on posted vouchers and view total volume per branch.',
  'ID på bokført bilag': 'Posted voucher ID',
  Liter: 'Litres',
  'Kilogram (kg)': 'Kilograms (kg)',
  'Stykk (stk)': 'Pieces (pcs)',
  Dyr: 'Animals',
  'Kubikkmeter (m3)': 'Cubic metres (m³)',
  Dekar: 'Decares (daa)',
  'Vare / beskrivelse': 'Item / description',
  'Melk / Torsk / Korn': 'e.g. Milk / Cod / Grain',
  'Dimensjonsverdi-ID (valgfritt)': 'Dimension value ID (optional)',
  'Driftsgren-ID': 'Branch ID',
  'Registrer mengde': 'Record quantity',
  'Sammendrag per driftsgren og enhet': 'Summary by branch and unit',
  'Sum mengde': 'Total quantity',
  Registreringer: 'Entries',
  'Registrerte mengder': 'Recorded quantities',

  // Dynamic strings for /toll-og-mva/
  'Bokfør innførselsmva': 'Post import VAT',
  'Du har ingen selskap å vise ennå.': 'You have no companies to show yet.',
  'Fangstmengde i kg må være et gyldig tall med maks tre desimaler.':
    'Catch quantity in kg must be a valid number with at most three decimals.',
  'Frakt og toll må være et gyldig beløp.':
    'Freight and duty must be a valid amount.',
  'Kompensasjonsbeløp (hele kr)': 'Compensation amount (whole NOK)',
  'Kunne ikke beregne forholdsmessig mva.':
    'Could not calculate proportional VAT.',
  'Kunne ikke bokføre bilaget.': 'Could not post the voucher.',
  'Kunne ikke bokføre fiskerioppgjøret.':
    'Could not post the fisheries settlement.',
  'Kunne ikke bokføre tolldeklarasjonen.':
    'Could not post the customs declaration.',
  'Kunne ikke forhåndsvise fiskerioppgjøret.':
    'Could not preview the fisheries settlement.',
  'Kunne ikke hente OSS/VOEC-oversikt.': 'Could not load OSS/VOEC overview.',
  'Kunne ikke hente driftsmiddelgruppering.':
    'Could not load fixed asset grouping.',
  'Kunne ikke hente mengderegistreringer.':
    'Could not load recorded quantities.',
  'Kunne ikke hente mva-kompensasjon.': 'Could not load VAT compensation.',
  'Kunne ikke hente tolldeklarasjoner.':
    'Could not load customs declarations.',
  'Kunne ikke lagre tilknytning.': 'Could not save mapping.',
  'Kunne ikke laste ned CSV.': 'Could not download CSV.',
  'Kunne ikke laste ned XML.': 'Could not download XML.',
  'Kunne ikke laste siden.': 'Could not load the page.',
  'Kunne ikke lese Tolletaten-filen.': 'Could not read the Tolletaten file.',
  'Kunne ikke registrere mengden.': 'Could not record the quantity.',
  'Kunne ikke registrere tolldeklarasjonen.':
    'Could not register the customs declaration.',
  'Mengde registrert på bilaget.': 'Quantity recorded on the voucher.',
  'Oppgi et gyldig bruttobeløp i NOK.': 'Enter a valid gross amount in NOK.',
  'Velg en XML-, CSV- eller ZIP-fil først.': 'Select an XML, CSV, or ZIP file first.',
  Klar: 'Ready',
  'Mangler tilkobling': 'Not connected',
  'Ikke konfigurert': 'Not configured',
  Importert: 'Imported',
  'Klar for import': 'Ready to import',
  Duplikat: 'Duplicate',
  'Utførsel (hoppet over)': 'Export (skipped)',
  Deklarasjonsoversikt: 'Declaration summary',
  'Kontrollerte meldinger fra Altinn': 'Checked messages from Altinn',
  'Forhåndsvisning av deklarasjoner': 'Preview of declarations',
  'Resultat per deklarasjon': 'Result per declaration',
  'Henter fra Altinn …': 'Fetching from Altinn …',
  'Importerer fra Altinn …': 'Importing from Altinn …',
  'Forhåndsviser …': 'Previewing …',
  'Importerer …': 'Importing …',
  'Fra-dato kan ikke være etter til-dato.': 'From date cannot be after to date.',
  'Kunne ikke sjekke Altinn-status for Tolletaten.':
    'Could not check Altinn status for Norwegian Customs.',
  'Kunne ikke hente tolldeklarasjoner fra Altinn.':
    'Could not fetch customs declarations from Altinn.',
  'Henting fra Altinn og Tolletaten krever et 9-sifret organisasjonsnummer på selskapet.':
    'Fetching from Altinn and Norwegian Customs requires a 9-digit organisation number on the company.',
  'Altinn-tilkobling for Tolletaten er ikke satt opp i denne installasjonen.':
    'Altinn connection for Norwegian Customs is not configured in this installation.',
  'Klar for henting av deklarasjonsoversikt fra Tolletaten via Altinn.':
    'Ready to fetch declaration summaries from Norwegian Customs via Altinn.',
  'Selskapets Altinn-systembruker mangler tilgang til Tolletatens deklarasjonsoversikt (deklarasjonsoversikt-altinn3). Oppdater systembrukeren under Innstillinger for selskapet.':
    "The company's Altinn system user lacks access to Norwegian Customs' declaration summary (deklarasjonsoversikt-altinn3). Update the system user under Company settings.",
  'Selskapet må ha en godkjent Altinn-systembruker med tilgang til Tolletaten for å hente tolldeklarasjoner. Sett opp systembrukeren under Innstillinger for selskapet.':
    'The company needs an approved Altinn system user with access to Norwegian Customs to fetch customs declarations. Set up the system user under Company settings.',
  'Fant ingen deklarasjonsoversikter fra Tolletaten i Altinn for valgt tidsrom.':
    'No declaration summaries from Norwegian Customs were found in Altinn for the selected period.',
  'Alle tolldeklarasjoner fra Altinn i tidsrommet er allerede registrert eller hoppet over.':
    'All customs declarations from Altinn in this period are already registered or skipped.',
  'Fant ingen importdeklarasjoner klare for import i de kontrollerte Altinn-meldingene.':
    'No import declarations ready to import were found in the checked Altinn messages.',
  'Ingen nye tolldeklarasjoner ble importert. Alle i tidsrommet var allerede registrert eller hoppet over.':
    'No new customs declarations were imported. All declarations in this period were already registered or skipped.',
  'Fant ingen importdeklarasjoner å importere i de kontrollerte Altinn-meldingene.':
    'No import declarations to import were found in the checked Altinn messages.',
  'Meldingen tilhører en annen ressurs eller et annet organisasjonsnummer og ble hoppet over.':
    'This message belongs to a different resource or organisation number and was skipped.',
  'Meldingen har ingen vedlegg.': 'This message has no attachments.',
  'Vedleggene er kryptert og kan ikke leses automatisk.':
    'The attachments are encrypted and cannot be read automatically.',
  'Meldingen inneholder bare PDF-vedlegg uten maskinlesbar XML- eller CSV-fil. Last opp filen manuelt eller åpne den i Altinn.':
    'This message only contains PDF attachments without a machine-readable XML or CSV file. Upload the file manually or open it in Altinn.',
  'Meldingen har ingen maskinlesbare XML-, CSV- eller ZIP-vedlegg.':
    'This message has no machine-readable XML, CSV, or ZIP attachments.',
  'vedlegget fra Altinn er tomt': 'The attachment from Altinn is empty.',
  'Vedlegget fra Altinn er for stort (maks 10 MB).':
    'The attachment from Altinn is too large (max 10 MB).',
  'utførsel/eksport, ikke innførselsmva': 'Export declaration, not import VAT',
  'deklarasjonsnummeret finnes allerede': 'Declaration number already exists',
  'klar for import': 'Ready to import',
  registrert: 'Registered',
  'deklarasjonen gjelder et annet organisasjonsnummer':
    'Declaration belongs to another organisation number',
  'mangler deklarasjonsnummer': 'Missing declaration number',
  'tolldeklarasjonsfilen gjelder et annet organisasjonsnummer enn dette selskapet':
    'The customs declaration file belongs to a different organisation number than this company',
  'fant ingen <Deklarasjon>- eller <Declaration>-elementer i XML-filen':
    'No <Deklarasjon> or <Declaration> elements found in the XML file',
  'CSV-filen er tom eller mangler gyldig overskriftsrad':
    'The CSV file is empty or missing a valid header row',
  'ZIP-filen inneholder ugyldig filsti': 'The ZIP archive contains an invalid file path',
  'ZIP-filen er skadet eller ugyldig': 'The ZIP archive is corrupted or invalid',
  'Passordbeskyttede ZIP-filer støttes ikke': 'Password-protected ZIP files are not supported',
  'Nøstede ZIP-arkiver støttes ikke': 'Nested ZIP archives are not supported',
  'En fil i ZIP-arkivet er for stor (maks 10 MB)':
    'A file inside the ZIP archive is too large (max 10 MB)',
  'ZIP-arkivet er for stort utpakket (maks 20 MB)':
    'The extracted ZIP archive is too large (max 20 MB)',
  'ZIP-filen inneholder ingen XML- eller CSV-filer':
    'The ZIP archive does not contain any XML or CSV files',
  '(mangler nr)': '(missing no.)',
  'Beskrivelse av trekk': 'Deduction description',
  'Brutto totalt': 'Gross total',
  'EU OSS mva': 'EU OSS VAT',
  'EU OSS netto': 'EU OSS net',
  'Fangst eks. mva': 'Catch excl. VAT',
  'Fradragsberettiget netto': 'Deductible net',
  'Grunnlag totalt': 'Total basis',
  'Ikke angitt': 'Not specified',
  'Ikke fradragsberettiget kostnad': 'Non-deductible expense',
  'Ikke gruppert': 'Ungrouped',
  'Kompensasjonsberettiget mva': 'Eligible compensation VAT',
  'Minstegrense (20 000 kr)': 'Minimum threshold (NOK 20,000)',
  'Netto til bank': 'Net to bank',
  'Oppgi en gyldig bilags-ID.': 'Enter a valid voucher ID.',
  'Oppgi en gyldig driftsmiddel-ID.': 'Enter a valid fixed asset ID.',
  'Oppgi en gyldig fangstverdi eks. mva i NOK.':
    'Enter a valid catch value excl. VAT in NOK.',
  'Oppgi en gyldig mengde ulik null.': 'Enter a valid non-zero quantity.',
  'Oppgi en gyldig tollverdi i NOK.': 'Enter a valid customs value in NOK.',
  'Over minstegrense': 'Above threshold',
  'Under minstegrense': 'Below threshold',
  'Sum trekk': 'Total deductions',
  'Uten driftsgren': 'No branch',
  'VOEC mva (NO)': 'VOEC VAT (NO)',
  'VOEC netto (NO)': 'VOEC net (NO)',
  Registrert: 'Registered',
  'VOEC (Norge B2C)': 'VOEC (Norway B2C)',
  'Utenfor EU/Norge': 'Outside EU/Norway',
  Lagavgift: 'Sales org fee',
  Produktavgift: 'Product levy',
  Mannskapslott: 'Crew share',
  'Annet trekk': 'Other deduction',
  'Kommunenummer må bestå av nøyaktig 4 sifre (for eksempel 0301 for Oslo).':
    'Municipality number must be exactly 4 digits (e.g. 0301 for Oslo).',
  'Oppgi fradragsprosent mellom 0 og 100.':
    'Enter a deductible percentage between 0 and 100.',
  'Fradragsprosent må være et tall med maks to desimaler.':
    'Deductible percentage must be a number with at most two decimals.',
  'Fradragsprosent må være mellom 0 og 100.':
    'Deductible percentage must be between 0 and 100.',

  // /saft/: Regnskapsdump & Kronel export banner
  'Kontroller og last ned SAF-T Financial (XML), portabel regnskapsdump med PDF-er og bilder, eller komplett dokumentarkiv til bokettersyn eller flytting.':
    'Validate and download SAF-T Financial (XML), a portable accounting dump with PDFs and images, or a complete document archive for audits or migration.',
  'Regnskapsdump (PDF, bilder og data)': 'Accounting dump (PDF, images, and data)',
  'Last ned hele regnskapet som en portabel ZIP-pakke uten SAF-T: alle bilag med tilhørende PDF-er og kvitteringsbilder, utstedte fakturaer og kreditnotaer (PDF og EHF), produkter, parter, kontoplan, CSV-rapporter (saldobalanse, hovedbok og bilagsjournal) og maskinlesbare JSON-filer. Pakken kan leses rett inn i':
    'Download your entire set of books as a portable ZIP archive without SAF-T: all vouchers with their PDFs and receipt images, issued invoices and credit notes (PDF and EHF), products, parties, chart of accounts, CSV reports (trial balance, general ledger, and voucher journal), and machine-readable JSON files. The archive imports straight into',
  '(«Flytt fra Myntos») eller tilbake i': '("Move from Myntos") or back into',
  'under «Hent regnskapet fra et annet program».': 'under "Import your books from another program".',
  'Last ned regnskapsdump (ZIP)': 'Download accounting dump (ZIP)',
  'Last ned dump for valgt år (ZIP)': 'Download dump for selected year (ZIP)',
  'Fungerer uavhengig av SAF-T-kontroll og inkluderer alle bilagsbilder og PDF-er. Fødselsnumre eksporteres aldri i klartekst (kun maskert).':
    'Works independently of SAF-T validation and includes every receipt image and PDF. National ID numbers are never exported in plaintext (masked only).',
  'Skal du flytte til et regnskapsprogram helt uten KI?':
    'Moving to an accounting program completely without AI?',
  ', er 100 % gratis, manuelt og helt uten kunstig intelligens. Regnskapsdumpen over leses rett inn i Kronel under «Flytt fra Myntos» med alle bilagsbilder og PDF-er.':
    ', is 100% free, manual, and completely without artificial intelligence. The accounting dump above imports directly into Kronel under "Move from Myntos" with every receipt image and PDF.',

  // /aarsregnskap/: prior-year file import & custom Brønnøysund account mapping
  'Tall i hele norske kroner (RR-0002-U). Fjorårstall hentes automatisk hvis forrige år er ført i Myntos, eller kan hentes fra Brønnøysund, importeres fra fil eller redigeres manuelt.':
    'Amounts in whole Norwegian kroner (RR-0002-U). Prior-year figures are loaded automatically if the previous year is kept in Myntos, or can be fetched from Brønnøysund, imported from a file, or edited manually.',
  'Importer XML/CSV': 'Import XML/CSV',
  'Importer fjorårstall fra fil (RR-0002 XML, næringsspesifikasjon eller saldobalanse)':
    'Import prior-year figures from file (RR-0002 XML, business statement, or trial balance)',
  'Støtter Brønnøysund RR-0002 / RR-0002-U XML (eller ZIP), Skatteetaten næringsspesifikasjon XML, eller saldobalanse i CSV-format. Tilpasset kontomapping under brukes automatisk ved import av næringsspesifikasjon og saldobalanse.':
    'Supports Brønnøysund RR-0002 / RR-0002-U XML (or ZIP), Skatteetaten business statement XML, or trial balance in CSV format. Custom account mapping below is applied automatically when importing a business statement or trial balance.',
  'XML-, ZIP- eller CSV-filer': 'XML, ZIP, or CSV files',
  'Importer fjorårstall': 'Import prior-year figures',
  'Kontomapping til Brønnøysund-linjer (RR-0002-U)':
    'Account mapping to Brønnøysund lines (RR-0002-U)',
  'Viser hvilken Brønnøysund-linje hver konto i regnskapet mappes til i årets årsregnskap. Endringer lagres på selskapet og arves automatisk til neste regnskapsår.':
    'Shows which Brønnøysund line each ledger account maps to in this year\'s annual accounts. Changes are saved on the company and inherited automatically for the next financial year.',
  'Brønnøysund-linje (RR-0002-U)': 'Brønnøysund line (RR-0002-U)',
  'Ingen bokførte kontoer i dette året ennå.': 'No posted accounts in this year yet.',
  'Lagre kontomapping': 'Save account mapping',
  'Tilbakestill til standard': 'Reset to default',

  // /aksjonaer/: RF-1086 restructuring & event-detail fields
  'Stiftelse (kontant, tingsinnskudd NF, omdanning T)':
    'Incorporation (cash, contribution in kind NF, conversion T)',
  'Nyemisjon (kontant, tingsinnskudd, fordring)':
    'Share issue (cash, contribution in kind, receivable)',
  'Overdragelse (kjøp/salg/arv/gave/kontinuitet)':
    'Transfer (purchase/sale/inheritance/gift/continuity)',
  'Utbytte / aksjonærlån (Post 8/21)': 'Dividend / shareholder loan (Post 8/21)',
  'Aksjesplitt (Post 10/24)': 'Share split (Post 10/24)',
  'Aksjespleis (Post 12/26)': 'Reverse share split (Post 12/26)',
  'Fondsemisjon (Post 10/14)': 'Bonus share issue (Post 10/14)',
  'Kapitalforhøyelse – økt pålydende (Post 15/29)':
    'Capital increase – increased par value (Post 15/29)',
  'Kapitalnedsettelse / tilbakebetaling overkurs (Post 13/16/17)':
    'Capital reduction / share premium repayment (Post 13/16/17)',
  'Tilbakebetaling av innbetalt kapital (Post 22)':
    'Repayment of paid-in capital (Post 22)',
  'Skattefri utfisjonering – redusert pålydende (Post 18/30)':
    'Tax-free demerger – reduced par value (Post 18/30)',
  'Skattefri fisjon – overtakende selskap (Post 10/24)':
    'Tax-free demerger – acquiring company (Post 10/24)',
  'Skattefri fisjon med sletting av aksjer (Post 12/26)':
    'Tax-free demerger with share cancellation (Post 12/26)',
  'Skattefri fusjon – overtakende selskap (Post 10/24)':
    'Tax-free merger – acquiring company (Post 10/24)',
  'Skattefri fusjon / trekantfusjon – avgang (Post 12/26)':
    'Tax-free merger / triangular merger – disposal (Post 12/26)',
  'Sammenslåing, deling eller korrigering av aksjeklasse (SD/C)':
    'Share class merge, split, or correction (SD/C)',
  'Likvidasjon / partiell likvidasjon / sletting (Post 11/25)':
    'Liquidation / partial liquidation / cancellation (Post 11/25)',
  'Klokkeslett (valgfritt, ved flere hendelser samme dag)':
    'Time of day (optional, for multiple events on the same day)',
  'Omorganisering og motpartsselskap (fusjon, fisjon, aksjeklasseendring)':
    'Restructuring and counterparty company (merger, demerger, share class change)',
  'Oppgi overdragende eller overtakende selskap slik Skatteetaten krever i post 10, 12, 15, 18, 24, 26, 29 og 30. Ved trekantfusjon eller trekantfisjon fyller du inn både overtakende selskaps org.nr. og overtakende morselskap under, og setter vederlagsaksjene kun på morselskapet.':
    'Specify the transferring or acquiring company as required by Skatteetaten in posts 10, 12, 15, 18, 24, 26, 29, and 30. For triangular mergers or demergers, enter both the acquiring company\'s org. no. and the acquiring parent company below, and record consideration shares on the parent company only.',
  'Motpartsselskapets org.nr. (9 siffer)': 'Counterparty company org. no. (9 digits)',
  'Motpartens aksjeklasse (01–13)': 'Counterparty share class (01–13)',
  'Motpartens ISIN (NO + 10 siffer, valgfritt)': 'Counterparty ISIN (NO + 10 digits, optional)',
  'Pålydende per motpartsaksje (kr)': 'Par value per counterparty share (NOK)',
  'Endring skattemessig innbetalt AK (kr, valgfritt)':
    'Change in tax paid-in share capital (NOK, optional)',
  'Endring skattemessig overkurs (kr, valgfritt)':
    'Change in tax share premium (NOK, optional)',
  'Trekantfusjon / trekantfisjon (overtakende morselskap, valgfritt)':
    'Triangular merger / demerger (acquiring parent company, optional)',
  'Overtakende morselskaps org.nr. (9 siffer)': 'Acquiring parent org. no. (9 digits)',
  'Morselskapets aksjeklasse (01–13)': 'Parent share class (01–13)',
  'Morselskapets ISIN (NO + 10 siffer, valgfritt)': 'Parent ISIN (NO + 10 digits, optional)',
  'Vederlagsaksjer i morselskap (antall)': 'Consideration shares in parent (count)',
  'Pålydende per vederlagsaksje i morselskap (kr)':
    'Par value per consideration share in parent (NOK)',

  // /skattemelding/: prior-year carry-forward values & temporary differences
  'Endring midlertidige forskjeller': 'Change in temporary differences',
  'Fremførbart underskudd fra tidligere år': 'Tax loss carryforward from prior years',
  'Fjorårets verdier, underskudd og midlertidige forskjeller':
    'Prior-year values, tax losses, and temporary differences',
  'Importer fjorårets næringsspesifikasjon og skattemelding (XML eller ZIP), hent fjoråret fra Skatteetaten, eller legg inn fremførbart underskudd, inngående egenkapital og midlertidige forskjeller direkte. Saldogrupper og gevinst- og tapskonto føres samtidig over til anleggsregisteret når regnskapsåret er åpent.':
    'Import last year\'s business statement and tax return (XML or ZIP), fetch last year from Skatteetaten, or enter tax loss carryforward, opening equity, and temporary differences directly. Declining-balance groups and gain/loss accounts are carried over to the fixed-asset register at the same time when the financial year is open.',
  'Importer fjorårets XML/ZIP': 'Import prior-year XML/ZIP',
  'Hent fjoråret fra Skatteetaten': 'Fetch prior year from Skatteetaten',
  'Importer fjorårets skattemelding / næringsspesifikasjon (XML eller ZIP)':
    'Import prior-year tax return / business statement (XML or ZIP)',
  'Last opp næringsspesifikasjon XML, skattemelding XML, Skatteetaten-konvolutt eller en ZIP-fil fra fjorårets årsoppgjør.':
    'Upload a business statement XML, tax return XML, Skatteetaten envelope, or a ZIP archive from last year\'s year-end closing.',
  'Fremførbart underskudd fra tidligere år (kr)': 'Tax loss carryforward from prior years (NOK)',
  'Inngående egenkapital, valgfri overstyring (kr)':
    'Opening equity, optional override (NOK)',
  'Bruk regnskapet': 'Use ledger balance',
  'Midlertidige forskjeller (regnskap vs. skatt)':
    'Temporary differences (accounting vs. tax)',
  'Legg til forskjell': 'Add difference',
  Forskjellstype: 'Difference type',
  'Regn. fjorår': 'Acct. prior yr',
  'Skatt fjorår': 'Tax prior yr',
  'Regn. i år': 'Acct. this yr',
  'Skatt i år': 'Tax this yr',
  'Ingen midlertidige forskjeller registrert for dette inntektsåret.':
    'No temporary differences recorded for this income year.',
  'Lagre fjorårsverdier': 'Save prior-year values',
  'SAF-T Financial XML krever et 9-sifret organisasjonsnummer. Bruk Excel-arbeidsboken eller portabel regnskapsdump (ZIP) under i stedet.':
    'SAF-T Financial XML requires a 9-digit organisation number. Use the Excel workbook or portable accounting dump (ZIP) below instead.',
  'Kari Nordmann, Styreleder Ola Hansen, Styremedlem':
    'Alex Smith, Chair of the Board\nTaylor Reed, Board Member',

  // --- Dynamic UI strings across tax, VAT, shareholder & year-end pages ---
  'Antall aksjer (for utbyttet)': 'Number of shares (for the dividend)',
  'Overkurs (kr, valgfri)': 'Share premium (NOK, optional)',
  'Oppdatert fra Brønnøysund.': 'Updated from Brønnøysund.',
  'Skattefri fusjon (tilgang / overtakende)': 'Tax-free merger (acquisition / acquiring)',
  'Skattefri fisjon (tilgang / overtakende)': 'Tax-free demerger (acquisition / acquiring)',
  'Skattefri fisjon med sletting (avgang)': 'Tax-free demerger with cancellation (disposal)',
  'Skattefri utfisjonering (redusert pålydende)': 'Tax-free spin-off (reduced par value)',
  'Sammenslåing/deling/korrigering av aksjeklasse':
    'Consolidation/split/correction of share class',
  'Endret etter innsending': 'Modified after submission',
  'Ser ut til å være sendt fra et annet program':
    'Appears to have been filed from another program',
  '(trekkes fra)': '(deducted)',
  'Passert for 1 dag siden': 'Passed 1 day ago',
  'Betal MVA i banken (PSD2)': 'Pay VAT via bank (PSD2)',
  'Betal krav i banken (PSD2)': 'Pay claim via bank (PSD2)',
  'Hent fra tidligere program': 'Import from previous program',
  'Har du allerede levert skattemeldingen for dette året i et annet program, trenger du ikke å levere den på nytt her.':
    'If you have already filed the tax return for this year in another program, you do not need to file it again here.',
  'Når skatteoppgjøret kommer kan du bokføre det under':
    'When the tax assessment arrives, you can post it under',
  'eller føre betaling av skatt under': 'or record the tax payment under',
  'Overtakende selskaps org.nr. (9 siffer)':
    'Acquiring company org. no. (9 digits)',
  'Overdragende selskaps org.nr. (9 siffer)':
    'Transferring company org. no. (9 digits)',
  'Motparts FNR (kontinuitet)': 'Counterparty national ID (continuity)',
  '11 siffer (GK/OK/ES)': '11 digits (GK/OK/ES)',
  'Motparts org.nr. (kontinuitet)': 'Counterparty org. no. (continuity)',
  '9 siffer (GK/OK)': '9 digits (GK/OK)',
  'Kildeskatt (%)': 'Withholding tax (%)',
  'Kildeskatt land (ISO-2)': 'Withholding tax country (ISO-2)',
  'Klarte ikke å lagre aksjeklassen.': 'Could not save the share class.',
  'Velg minst en RF-1086 XML- eller ZIP-fil først.':
    'Choose at least one RF-1086 XML or ZIP file first.',
  'Importerer RF-1086 fra XML …': 'Importing RF-1086 from XML …',
  'Klarte ikke å importere RF-1086 XML.': 'Could not import RF-1086 XML.',
  Telling: 'Count',
  Ulest: 'Unread',
  'Velg minst en XML- eller ZIP-fil først.':
    'Choose at least one XML or ZIP file first.',
  'Importerer fjorårets skattemelding og næringsspesifikasjon …':
    "Importing last year's tax return and business statement …",
  'Fjorårsverdier importert.': 'Prior-year values imported.',
  'Klarte ikke å importere fjorårets skattemelding.':
    "Could not import last year's tax return.",
  'Hentet fjorårets verdier fra Skatteetaten.':
    'Fetched prior-year values from Skatteetaten.',
  'Klarte ikke å hente fjorårets skattemelding fra Skatteetaten.':
    "Could not fetch last year's tax return from Skatteetaten.",
  'Ugyldig beløp for fremførbart underskudd (bruk f.eks. 42500,00).':
    'Invalid amount for tax loss carryforward (e.g. 42500.00).',
  'Ugyldig beløp for inngående egenkapital.':
    'Invalid amount for opening equity.',
  'Ugyldig beløp i en midlertidig forskjell. Bruk tall med inntil 2 desimaler.':
    'Invalid amount in a temporary difference. Use numbers with up to 2 decimals.',
  'Lagrer fjorårsverdier …': 'Saving prior-year values …',
  'Fjorårsverdier og midlertidige forskjeller er lagret.':
    'Prior-year values and temporary differences have been saved.',
  'Klarte ikke å lagre fjorårsverdier.': 'Could not save prior-year values.',
};

const bundle: TranslationBundle = {
  exact: { ...EXACT, ...MVA_REG_EXACT },
  patterns: PATTERNS,
};

export default bundle;
