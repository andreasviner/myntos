/**
 * English translation bundle for bookkeeping routes:
 * /kontantstrom/, /bilag/, /manuelt-bilag/, /regnskap/, /kontoplan/,
 * /avdelinger/, /perioder/, /periodisering/, /anlegg/, /avstemming/,
 * /inngaende-balanse/, /tidligere-program/.
 */

import type { PatternRule, TranslationBundle } from '../../types';

const NB_MONTH_TO_EN: Record<string, string> = {
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  mai: 'May',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

function translateMonth(raw: string): string {
  return NB_MONTH_TO_EN[raw.toLowerCase()] ?? raw;
}

const PATTERNS: readonly PatternRule[] = [
  // --- Shared dynamic patterns across bookkeeping pages ---
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^(\d+) bilag$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'voucher' : 'vouchers'}`,
  },
  {
    pattern: /^Måned (\d+)$/,
    replace: 'Month $1',
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember) (\d{4})$/i,
    replace: (_m, mon, year) => `${translateMonth(mon)} ${year}`,
  },

  // --- /kontantstrom/ ---
  {
    pattern: /^(\d+) føringer mangler$/,
    replace: '$1 entries missing receipts',
  },
  {
    pattern: /^(\d+) føring(?:er)? i (\d{4})$/,
    replace: (_m, n, year) => `${n} ${n === '1' ? 'entry' : 'entries'} in ${year}`,
  },
  {
    pattern: /^Bilag (.+) er rettet · Nytt bilag (.+)$/,
    replace: 'Voucher $1 corrected · New voucher $2',
  },
  {
    pattern: /^Inntekt registrert · Bilag (.+)$/,
    replace: 'Income recorded · Voucher $1',
  },
  {
    pattern: /^Betaling registrert · Bilag (.+)$/,
    replace: 'Payment recorded · Voucher $1',
  },
  {
    pattern: /^(.+ kr) (inn|ut)((?: · .*)?)$/,
    replace: (_m, amount, dir, rest) => {
      const enRest = rest
        .replace(/ · 1 bilagsfil lagret$/, ' · 1 supporting file saved')
        .replace(/ · (\d+) bilagsfiler lagret$/, ' · $1 supporting files saved');
      return `${amount} ${dir === 'inn' ? 'in' : 'out'}${enRest}`;
    },
  },
  {
    pattern: /^(\d+) bilagsfiler lagret$/,
    replace: '$1 supporting files saved',
  },
  {
    pattern: /^Bilagsfiler \((\d+)\)$/,
    replace: 'Supporting files ($1)',
  },
  {
    pattern: /^Vis de (\d+) filene$/,
    replace: 'Show all $1 files',
  },
  {
    pattern: /^Rediger bilag (.+)$/,
    replace: 'Edit voucher $1',
  },
  {
    pattern: /^Bilag (.+) er motpostert\.$/,
    replace: 'Voucher $1 has been reversed.',
  },
  {
    pattern: /^Sammensatt bilag, (\d+) linjer$/,
    replace: 'Split entry, $1 lines',
  },
  {
    pattern: /^Beløp, linje (\d+)$/,
    replace: 'Amount, line $1',
  },
  {
    pattern: /^Type, linje (\d+)$/,
    replace: 'Type, line $1',
  },
  {
    pattern: /^Mva-kode, linje (\d+)$/,
    replace: 'VAT code, line $1',
  },
  {
    pattern: /^Konto, linje (\d+)$/,
    replace: 'Account, line $1',
  },
  {
    pattern: /^Velg hva linje (\d+) gjaldt\.$/,
    replace: 'Select what line $1 was for.',
  },
  {
    pattern: /^Skriv beløpet på linje (\d+), større enn null\.$/,
    replace: 'Enter an amount greater than zero on line $1.',
  },
  {
    pattern:
      /^Vi kan ikke lese beløpet på linje (.+)\. Skriv det med komma eller punktum foran ørene, som 1 250,50\.$/,
    replace:
      'Cannot read the amount on line $1. Use a comma or dot before the decimals, such as 1,250.50.',
  },
  {
    pattern:
      /^Til sammen (.+) (inn på|ut fra) kontoen\. Sjekk at det stemmer med det banken viser\.$/,
    replace: (_m, amount, dir) =>
      `Total ${amount} ${dir === 'inn på' ? 'into' : 'out of'} the account. Check that this matches your bank statement.`,
  },
  {
    pattern: /^Leser (\d+) dokumenter … bilder tar litt tid\.$/,
    replace: 'Reading $1 documents … images take a moment.',
  },
  {
    pattern: /^Dra PDF-en hit, eller velg fil\. Maks (.+)\.$/,
    replace: 'Drop the PDF here, or choose a file. Max $1.',
  },
  {
    pattern: /^Betaling av mva for (.+)$/,
    replace: 'VAT payment for $1',
  },
  {
    pattern: /^Tilbakebetaling av mva for (.+)$/,
    replace: 'VAT refund for $1',
  },
  {
    pattern: /^Betalingen for (.+) er allerede ført, som bilag (.+)\.$/,
    replace: 'The payment for $1 has already been recorded as voucher $2.',
  },
  {
    pattern: /^Denne meldingen for (.+) har ingen betaling å føre\.$/,
    replace: 'This return for $1 has no payment to record.',
  },
  {
    pattern:
      /^Betalingen på bilag (.+) skjedde ikke, og skal ut av regnskapet\?\s+Den opprinnelige føringen blir stående og en motsatt føring legges ved siden av, slik bokføringsloven krever\. Skal betalingen bli stående, men med andre opplysninger, bruk «Rediger» i stedet\.$/,
    replace:
      'Did the payment on voucher $1 not happen and should be removed from the books? The original entry remains in the ledger and an offsetting reversal is posted alongside it, as required by the Norwegian Bookkeeping Act. If the payment did take place with different details, use "Edit" instead.',
  },
  {
    pattern:
      /^Du redigerer bilag (.+)\. Når du lagrer, blir den opprinnelige føringen motpostert og den rettede lagt inn, slik bokføringsloven krever\. Regnskapet viser da alle tre\.$/,
    replace:
      'You are editing voucher $1. When you save, the original entry is reversed and the corrected one is posted, as required by the Norwegian Bookkeeping Act. The ledger will show all three.',
  },
  {
    pattern:
      /^Selskapet var mva-registrert på denne datoen \(til og med (.+)\), så mva-koder er tilgjengelige\.$/,
    replace:
      'The company was VAT-registered on this date (through $1), so VAT codes are available.',
  },
  {
    pattern:
      /^Vi fikk ikke lagt (.+) inn som motpart, så betalingen er ikke ført\. Velg «ingen valgt» og før den, eller prøv igjen\.$/,
    replace:
      'Could not add $1 as a counterparty, so the payment was not recorded. Select "none selected" and record it, or try again.',
  },
  {
    pattern:
      /^Føringen er lagret, men disse dokumentene ble ikke lastet opp: (.+)\. Legg dem ved på nytt fra registeret under\.$/,
    replace:
      'The entry has been saved, but these documents failed to upload: $1. Attach them again from the register below.',
  },
  {
    pattern: /^Vi fikk ikke lest bilaget: (.+) Fyll ut skjemaet selv\.$/,
    replace: 'Could not read the receipt: $1 Fill in the form manually.',
  },
  {
    pattern: /^(.+) bilag\. Legg ved PDF-en i registeret under\.$/,
    replace: '$1 voucher. Attach the PDF in the register below.',
  },

  // --- /bilag/ ---
  {
    pattern: /^Dokumenter i bilag (.+)$/,
    replace: 'Documents in voucher $1',
  },
  {
    pattern: /^Vis linjene i bilag (.+)$/,
    replace: 'Show lines in voucher $1',
  },
  {
    pattern: /^Konto (\d+)(.*): (\d+) bilag\. Saldo før perioden (.+), etter (.+)\.$/,
    replace: (_m, acc, desc, n, before, after) =>
      `Account ${acc}${desc}: ${n} ${n === '1' ? 'voucher' : 'vouchers'}. Balance before period ${before}, after ${after}.`,
  },
  {
    pattern: /^Konto (\d+)(.*): (.+)\. Saldo før perioden (.+), etter (.+)\.$/,
    replace: 'Account $1$2: $3. Balance before period $4, after $5.',
  },
  {
    pattern: /^(\d+) bilag, viser (\d+)\.$/,
    replace: (_m, total, shown) =>
      `${total} ${total === '1' ? 'voucher' : 'vouchers'}, showing ${shown}.`,
  },

  // --- /manuelt-bilag/ ---
  {
    pattern: /^Førte manuelle bilag i (\d{4})$/,
    replace: 'Posted manual journal entries in $1',
  },
  {
    pattern: /^Ingen manuelle bilag i (\d{4})\.$/,
    replace: 'No manual journal entries in $1.',
  },
  {
    pattern:
      /^Regnskapsåret (\d{4}) er avsluttet og tar ikke imot nye bilag\. Det gjenåpnes under Årsavslutning\.$/,
    replace:
      'Financial year $1 is closed and does not accept new vouchers. Reopen it under Year-end closing.',
  },
  {
    pattern: /^Rett bilag (.+)$/,
    replace: 'Correct voucher $1',
  },
  {
    pattern: /^Beløpet på linje (\d+) kan ikke leses\.$/,
    replace: 'The amount on line $1 cannot be read.',
  },
  {
    pattern: /^(.+) \(mva, lagt til av Myntos\)$/,
    replace: '$1 (VAT, added by Myntos)',
  },
  {
    pattern:
      /^Dette erstatter bilag (.+)\. Det gamle reverseres i sin egen periode, og dette føres datert (.+)\. Alle tre blir stående i regnskapet\.$/,
    replace:
      'This replaces voucher $1. The old voucher is reversed in its own period, and this one is posted dated $2. All three remain in the ledger.',
  },
  {
    pattern:
      /^Dette føres som ett bilag datert (.+) i journalen for manuelle bilag\. Det kan ikke endres etterpå, bare rettes eller reverseres\.$/,
    replace:
      'This will be posted as a single voucher dated $1 in the manual journal. It cannot be edited afterwards, only corrected or reversed.',
  },
  {
    pattern: /^Lastes opp når bilaget er ført: (.+)\.$/,
    replace: 'Will be uploaded once the voucher is posted: $1.',
  },
  {
    pattern: /^Bilaget er ført som (.+)\.$/,
    replace: 'The voucher has been posted as $1.',
  },
  {
    pattern: /^Bilag (.+) er reversert med bilag (.+)\.$/,
    replace: 'Voucher $1 has been reversed with voucher $2.',
  },
  {
    pattern:
      /^Bilag (.+) er rettet\. Reverseringen og det nye bilaget (.+) står i listen\.$/,
    replace:
      'Voucher $1 has been corrected. The reversal and the new voucher $2 appear in the list.',
  },
  {
    pattern: /^Lagt ved bilag (.+)\.$/,
    replace: 'Attached to voucher $1.',
  },
  {
    pattern: /^Disse ble ikke lagret: (.+)\.$/,
    replace: 'These were not saved: $1.',
  },
  {
    pattern:
      /^(.+) Disse dokumentene ble ikke lagret: (.+)\. Legg dem ved på nytt fra listen under\.$/,
    replace:
      '$1 These documents were not saved: $2. Attach them again from the list below.',
  },
  {
    pattern: /^Retter (.+)\.$/,
    replace: 'Corrects $1.',
  },
  {
    pattern: /^Rettet med (.+)\.$/,
    replace: 'Corrected by $1.',
  },
  {
    pattern: /^Reverserer (.+)\.$/,
    replace: 'Reverses $1.',
  },
  {
    pattern: /^Reversert med (.+)\.$/,
    replace: 'Reversed by $1.',
  },

  // --- /regnskap/ ---
  {
    pattern: /^Resultatregnskap \((.+)\)$/,
    replace: 'Income statement ($1)',
  },
  {
    pattern: /^Balanse per (.+)$/,
    replace: 'Balance sheet as of $1',
  },
  {
    pattern: /^Balanseposter bokført til og med (.+) \((\d+) bilag i valgt periode\)\.$/,
    replace: (_m, date, n) =>
      `Balance sheet items posted through ${date} (${n} ${n === '1' ? 'voucher' : 'vouchers'} in selected period).`,
  },
  {
    pattern: /^Per (.+)$/,
    replace: 'As of $1',
  },
  {
    pattern: /^Forfall (.+)$/,
    replace: 'Due $1',
  },
  {
    pattern: /^Hovedbok konto (.+)$/,
    replace: 'General ledger account $1',
  },
  {
    pattern: /^Vis alle (\d+) årene$/,
    replace: 'Show all $1 years',
  },
  {
    pattern: /^Vis de siste (\d+) årene$/,
    replace: 'Show the last $1 years',
  },
  {
    pattern: /^Ufordelt: (.+)$/,
    replace: 'Unallocated: $1',
  },
  {
    pattern: /^ført til (.+)$/,
    replace: 'posted through $1',
  },
  {
    pattern: /^(.+) - Org\.nr\. (.+)$/,
    replace: '$1 - Org. no. $2',
  },
  {
    pattern:
      /^Sum per part \((.+)\) stemmer på øret med saldoen på konto (.+) per (.+)\.$/,
    replace:
      'Total across parties ($1) matches the balance on account $2 to the øre as of $3.',
  },
  {
    pattern:
      /^Det står (.+) på konto (.+) uten part, slik at sum parter \((.+)\) \+ ufordelt \((.+)\) = saldo hovedbok \((.+)\)\.$/,
    replace:
      'There is $1 on account $2 without a party assigned, so total parties ($3) + unallocated ($4) = general ledger balance ($5).',
  },

  // --- /kontoplan/ ---
  {
    pattern: /^Slette konto (\d+) (.+)\?$/,
    replace: 'Delete account $1 $2?',
  },
  {
    pattern:
      /^Foreslått ut fra nummeret: (.+)\. Et forslag, ikke en avgjørelse: velg en annen post hvis den passer bedre\.$/,
    replace:
      'Suggested from the account number: $1. This is a suggestion, not final: choose another line if it fits better.',
  },
  {
    pattern:
      /^Skatteetaten har ikke publisert postene for (\d{4}) ennå\. Valgene under er fra listen for (\d{4}), og SAF-T-kontrollen sier fra om at året ikke er kontrollert mot sin egen\.$/,
    replace:
      'Skatteetaten has not yet published the business specification lines for $1. The options below are from the $2 list, and the SAF-T check will note that the year has not been verified against its own list.',
  },
  {
    pattern:
      /^Slått på, fordi selskapet er registrert med næringskode (.+), som er jord- eller skogbruk\.$/,
    replace:
      'Enabled because the company is registered with NACE industry code $1, which is agriculture or forestry.',
  },
  {
    pattern:
      /^(Konto|Kontoene) (.+) fantes fra før med et annet navn og er ikke endret\. Landbrukstypene som bruker (det nummeret|de numrene), fører dit\.$/,
    replace: (_m, noun, nums, ref) =>
      `${noun === 'Konto' ? 'Account' : 'Accounts'} ${nums} already existed with a different name and ${noun === 'Konto' ? 'was' : 'were'} not changed. Agriculture payment types using ${ref === 'det nummeret' ? 'that number' : 'those numbers'} will post there.`,
  },

  // --- /avdelinger/ ---
  {
    pattern: /^Resultat per (.+)$/,
    replace: 'Profit & loss by $1',
  },
  {
    pattern: /^Slette «(.+)» med alle verdiene\?$/,
    replace: 'Delete "$1" and all its values?',
  },
  {
    pattern: /^Slette (.+)\?$/,
    replace: 'Delete $1?',
  },
  {
    pattern:
      /^(\d+) linjer fra et annet program var bare delvis fordelt\. Resten står under «(.+)»\.$/,
    replace:
      '$1 lines imported from another program were only partially allocated. The remainder appears under "$2".',
  },

  // --- /perioder/ ---
  {
    pattern: /^Viser (\d+)-(\d+) av (\d+) hendelser$/,
    replace: 'Showing $1–$2 of $3 events',
  },
  {
    pattern: /^Låst (.+) av (.+)$/,
    replace: 'Locked $1 by $2',
  },
  {
    pattern: /^Sist låst opp (.+) av (.+)$/,
    replace: 'Last unlocked $1 by $2',
  },
  {
    pattern: /^Begrunnelse: (.+)$/,
    replace: 'Reason: $1',
  },
  {
    pattern: /^Siste begrunnelse: (.+)$/,
    replace: 'Latest reason: $1',
  },
  {
    pattern: /^Notat: (.+)$/,
    replace: 'Note: $1',
  },
  {
    pattern: /^Perioden (.+) ble låst\.$/,
    replace: 'Period $1 was locked.',
  },
  {
    pattern: /^Perioden (.+) ble låst opp og begrunnelsen er lagret\.$/,
    replace: 'Period $1 was unlocked and the reason has been saved.',
  },
  {
    pattern: /^Alle månedene til og med (.+) er allerede låst\.$/,
    replace: (_m, mon) => `All months through ${translateMonth(mon)} are already locked.`,
  },
  {
    pattern: /^Låste (\d+) måned\(er\) til og med (.+) (\d{4})\.$/,
    replace: (_m, n, mon, year) =>
      `Locked ${n} ${n === '1' ? 'month' : 'months'} through ${translateMonth(mon)} ${year}.`,
  },

  // --- /periodisering/ ---
  {
    pattern: /^Bokfør forfalte \((\d+)\)$/,
    replace: 'Post due ($1)',
  },
  {
    pattern: /^Vis terminer \((\d+)\)$/,
    replace: 'Show instalments ($1)',
  },
  {
    pattern: /^Årsak til avbrudd: (.+)$/,
    replace: 'Cancellation reason: $1',
  },
  {
    pattern:
      /^Periodiseringsplanen «(.+)» er opprettet og (\d+) forfalte terminer ble bokført\.$/,
    replace: (_m, name, n) =>
      `Accrual schedule "${name}" has been created and ${n} due ${n === '1' ? 'instalment was' : 'instalments were'} posted.`,
  },
  {
    pattern: /^Periodiseringsplanen «(.+)» er opprettet\.$/,
    replace: 'Accrual schedule "$1" has been created.',
  },
  {
    pattern: /^Termin (\d+) ble bokført som bilag (.+)\.$/,
    replace: 'Instalment $1 was posted as voucher $2.',
  },
  {
    pattern: /^Bokførte (\d+) bilag \((.+)\)\.$/,
    replace: (_m, n, nos) => `Posted ${n} ${n === '1' ? 'voucher' : 'vouchers'} (${nos}).`,
  },
  {
    pattern: /^Tilbakeførte (\d+) bilag \((.+)\)\.$/,
    replace: (_m, n, nos) => `Reversed ${n} ${n === '1' ? 'voucher' : 'vouchers'} (${nos}).`,
  },
  {
    pattern:
      /^Gjenværende terminer for «(.+)» ble avbrutt\. Bokførte bilag er urørt\.$/,
    replace:
      'Remaining instalments for "$1" were cancelled. Posted vouchers remain unchanged.',
  },
  {
    pattern: /^Begrunnelse for å tilbakeføre termin (\d+) \((.+)\), minst 10 tegn$/,
    replace: 'Reason for reversing instalment $1 ($2), at least 10 characters',
  },
  {
    pattern: /^Omklassifisering (.+): Debet (\d+) (.+) \/ Kredit (\d+) (.+)$/,
    replace: 'Reclassification $1: Debit $2 $3 / Credit $4 $5',
  },

  // --- /anlegg/ ---
  {
    pattern: /^Saldogruppe ([a-z])$/i,
    replace: 'Depreciation group $1',
  },
  {
    pattern: /^Lineær månedlig \((\d+) mnd\)$/,
    replace: 'Straight-line monthly ($1 mo)',
  },
  {
    pattern: /^Avskrivninger (\d{4}), ført med bilag (.+)$/,
    replace: 'Depreciation $1, posted as voucher $2',
  },
  {
    pattern: /^Avskrivninger (\d{4})$/,
    replace: 'Depreciation $1',
  },
  {
    pattern: /^Før avskrivningene for (\d{4})$/,
    replace: 'Post depreciation for $1',
  },
  {
    pattern: /^Avskrivningene for (\d{4}) er ført med bilag (.+)\.$/,
    replace: 'Depreciation for $1 has been posted as voucher $2.',
  },
  {
    pattern: /^Avskrivningene for (\d{4}) er reversert med bilag (.+)\.$/,
    replace: 'Depreciation for $1 has been reversed with voucher $2.',
  },
  {
    pattern: /^Avskrivningen er reversert med bilag (.+)\.$/,
    replace: 'Depreciation has been reversed with voucher $1.',
  },
  {
    pattern: /^Nedskrivningen er reversert med bilag (.+)\.$/,
    replace: 'The write-down has been reversed with voucher $1.',
  },
  {
    pattern: /^Månedlig regnskapsmessig avskrivning \((.+) (\d{4})\)$/,
    replace: (_m, mon, year) =>
      `Monthly accounting depreciation (${translateMonth(mon)} ${year})`,
  },
  {
    pattern:
      /^Månedlig avskrivning for (.+) (\d{4}) er ført med bilag (.+) \((.+)\)\.$/,
    replace: (_m, mon, year, no, total) =>
      `Monthly depreciation for ${translateMonth(mon)} ${year} has been posted as voucher ${no} (${total}).`,
  },
  {
    pattern: /^Månedlig avskrivning var allerede ført med bilag (.+)\.$/,
    replace: 'Monthly depreciation was already posted as voucher $1.',
  },
  {
    pattern: /^Regnskapsmessige og skattemessige forskjeller (\d{4})$/,
    replace: 'Accounting and tax differences $1',
  },
  {
    pattern: /^Ført \(bilag (.+)\)$/,
    replace: 'Posted (voucher $1)',
  },
  {
    pattern: /^Klar til føring per (.+): (.+) \((\d+) driftsmidler\)\.$/,
    replace: (_m, date, total, n) =>
      `Ready to post as of ${date}: ${total} (${n} ${n === '1' ? 'asset' : 'assets'}).`,
  },
  {
    pattern: /^Allerede ført for måneden: (.+)\.$/,
    replace: 'Already posted for this month: $1.',
  },
  {
    pattern: /^Endre «(.+)»$/,
    replace: 'Edit "$1"',
  },
  {
    pattern: /^Avgang for «(.+)»$/,
    replace: 'Disposal of "$1"',
  },
  {
    pattern: /^Avgangen for «(.+)» er registrert\.$/,
    replace: 'Disposal of "$1" has been recorded.',
  },
  {
    pattern: /^Avgangen for «(.+)» er fjernet\.$/,
    replace: 'Disposal of "$1" has been undone.',
  },
  {
    pattern: /^Nedskrivning for «(.+)»$/,
    replace: 'Write-down of "$1"',
  },
  {
    pattern: /^Nedskrivning på (.+) for «(.+)» er ført med bilag (.+)\.$/,
    replace: 'Write-down of $1 for "$2" has been posted as voucher $3.',
  },
  {
    pattern: /^Oppgi begrunnelse for å reversere nedskrivningen \(bilag (.+)\):$/,
    replace: 'Enter a reason for reversing the write-down (voucher $1):',
  },
  {
    pattern:
      /^Reversere avskrivningene for (\d{4})\? Bilaget blir stående, med en reversering ved siden av\.$/,
    replace:
      'Reverse depreciation for $1? The voucher remains in the ledger alongside a reversal entry.',
  },
  {
    pattern: /^Reversere månedlig avskrivning \(bilag (.+)\)\? Oppgi gjerne årsak:$/,
    replace: 'Reverse monthly depreciation (voucher $1)? Optionally enter a reason:',
  },
  {
    pattern:
      /^Slette «(.+)» fra anleggsregisteret\? Bruk «Registrer avgang» hvis det er solgt eller kassert\.$/,
    replace:
      'Delete "$1" from the fixed asset register? Use "Record disposal" if it was sold or scrapped.',
  },
  {
    pattern:
      /^Driftsmidlet ble levert før (\d{4}), det første året registeret dekker\. Oppgi saldoverdien ved inngangen til (\d{4})\.$/,
    replace:
      'The asset was delivered before $1, the first year covered by the register. Enter the tax written-down value at the start of $2.',
  },
  {
    pattern:
      /^Gevinst- og tapskontoen: grunnlag (.+), inntektsført (.+), fradragsført (.+), utgående (.+)\. Den føres bare i skattemeldingen\.$/,
    replace:
      'Gain and loss account: basis $1, recognised as income $2, deducted $3, closing balance $4. Reported in the tax return only.',
  },
  {
    pattern:
      /^(Skattepliktig forskjell \(grunnlag for utsatt skatt\)|Fradragsberettiget forskjell \(grunnlag for utsatt skattefordel\)|Ingen midlertidig forskjell): (.+)\. Beregnet utsatt skatt \(22 %\): (.+)\.$/,
    replace: (_m, kind, diff, tax) => {
      const label =
        kind.startsWith('Skattepliktig')
          ? 'Taxable temporary difference (deferred tax liability basis)'
          : kind.startsWith('Fradragsberettiget')
            ? 'Deductible temporary difference (deferred tax asset basis)'
            : 'No temporary difference';
      return `${label}: ${diff}. Estimated deferred tax (22%): ${tax}.`;
    },
  },
  {
    pattern: /^Bilag (.+), (\d{4}-\d{2}-\d{2}): (.+) \(reversert\)$/,
    replace: 'Voucher $1, $2: $3 (reversed)',
  },
  {
    pattern: /^Bilag (.+), (\d{4}-\d{2}-\d{2}): (.+)$/,
    replace: 'Voucher $1, $2: $3',
  },

  // --- /avstemming/ ---
  {
    pattern: /^Kontoer: (.+)$/,
    replace: 'Accounts: $1',
  },
  {
    pattern: /^Saldo 2500: (.+)$/,
    replace: 'Balance 2500: $1',
  },
  {
    pattern: /^Saldo 2540: (.+)$/,
    replace: 'Balance 2540: $1',
  },
  {
    pattern: /^Forskuddsskatt er bokført som bilag (.+) i (.+)\.$/,
    replace: 'Advance tax has been posted as voucher $1 in $2.',
  },
  {
    pattern: /^Skatteoppgjør for (\d{4}) er bokført som bilag (.+) i (.+)\.$/,
    replace: 'Tax settlement for $1 has been posted as voucher $2 in $3.',
  },
  {
    pattern: /^(\d+) områder? har avvik som bør følges opp før periodelås eller årsavslutning\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'area has a discrepancy' : 'areas have discrepancies'} that should be reviewed before period lock or year-end closing.`,
  },
  {
    pattern: /^Ingen avvik funnet, men (\d+) områder? mangler eksternt grunnlag\.$/,
    replace: (_m, n) =>
      `No discrepancies found, but ${n} ${n === '1' ? 'area is' : 'areas are'} missing external supporting data.`,
  },

  // --- /inngaende-balanse/ ---
  {
    pattern: /^Inngående balanse er ført som bilag (.+), og saldobalansen er arkivert som bilag \((.+)\)\.$/,
    replace:
      'Opening balance has been posted as voucher $1, and the trial balance is archived as voucher ($2).',
  },
  {
    pattern: /^Inngående balanse er ført som bilag (.+)\.$/,
    replace: 'Opening balance has been posted as voucher $1.',
  },
  {
    pattern: /^Inngående balanse er reversert med bilag (.+)\.$/,
    replace: 'Opening balance has been reversed with voucher $1.',
  },
  {
    pattern:
      /^Dette føres som ett bilag per 1\. januar (\d{4}) i journalen for inngående balanse\.$/,
    replace:
      'This will be posted as a single voucher as of 1 January $1 in the opening balance journal.',
  },
  {
    pattern:
      /^Dette erstatter den førte balansen\. Den gamle reverseres, og denne føres per 1\. januar (\d{4})\.$/,
    replace:
      'This replaces the posted opening balance. The old one is reversed, and this one is posted as of 1 January $1.',
  },
  {
    pattern:
      /^Filen har saldoer på (\d+) kontoer som ikke er i kontoplanen, og åpne poster på (\d+) kunder og leverandører som ikke er registrert\. De legges til med navnet, nummeret og grupperingen fra filen\.$/,
    replace:
      'The file contains balances on $1 accounts not in your chart of accounts, and open items for $2 unregistered customers and suppliers. They will be added with the name, number, and grouping from the file.',
  },
  {
    pattern:
      /^La til (\d+) kontoer og (\d+) kunder og leverandører, og leste filen på nytt\. Se over linjene og kontroller\.$/,
    replace:
      'Added $1 accounts and $2 customers and suppliers, and re-read the file. Review the lines and validate.',
  },
  {
    pattern: /^Legger til konto (\d+) … (\d+) av (\d+)$/,
    replace: 'Adding account $1 … $2 of $3',
  },
  {
    pattern: /^Legger til (.+) … (\d+) av (\d+)$/,
    replace: 'Adding $1 … $2 of $3',
  },
  {
    pattern: /^(\d+) av (\d+) ble lagt til før dette\.$/,
    replace: '$1 of $2 were added before this.',
  },
  {
    pattern:
      /^Leste (\d+) linjer fra SAF-T-filen(?: fra (.+))? \((inngående|utgående) saldoer for (\d{4})\)\. Saldobalansen arkiveres automatisk som PDF-bilag ved føring\.$/,
    replace: (_m, n, sw, which, year) =>
      `Read ${n} lines from the SAF-T file${sw ? ` from ${sw}` : ''} (${which === 'inngående' ? 'opening' : 'closing'} balances for ${year}). The trial balance is automatically archived as a PDF attachment upon posting.`,
  },
  {
    pattern:
      /^Leste (\d+) kontoer fra filen\. Saldobalansen arkiveres automatisk som PDF-bilag ved føring\.$/,
    replace:
      'Read $1 accounts from the file. The trial balance is automatically archived as a PDF attachment upon posting.',
  },

  // --- /tidligere-program/ ---
  {
    pattern: /^Før ([\d\s\u00a0]+) bilag$/,
    replace: 'Post $1 vouchers',
  },
  {
    pattern: /^Ta vare på ([\d\s\u00a0]+) dokument(?:er)?$/,
    replace: (_m, n) => `Keep ${n} ${n.trim() === '1' ? 'document' : 'documents'}`,
  },
  {
    pattern: /^Laster opp … (\d+) %$/,
    replace: 'Uploading … $1%',
  },
  {
    pattern:
      /^Laster opp … (.+) av (.+)\. Hold siden åpen til (filene|utskriftene) er oppe\.$/,
    replace: (_m, sent, total, kind) =>
      `Uploading … ${sent} of ${total}. Keep this page open until the ${kind === 'filene' ? 'files' : 'printouts'} finish uploading.`,
  },
  {
    pattern: /^Merker (\d+) av (\d+) …$/,
    replace: 'Marking $1 of $2 …',
  },
  {
    pattern: /^Feil org\.nr\. \((.+)\)$/,
    replace: 'Wrong org. no. ($1)',
  },
  {
    pattern: /^Avslutt (\d{4})$/,
    replace: 'Close $1',
  },
  {
    pattern: /^Søk i (.+)$/,
    replace: 'Search in $1',
  },
  {
    pattern: /^Bilag (.+)$/,
    replace: 'Voucher $1',
  },
  {
    pattern: /^(\d+) funn å rette før føring: (.+)$/,
    replace: (_m, n, msg) =>
      `${n} ${n === '1' ? 'issue' : 'issues'} to fix before posting: ${msg}`,
  },
  {
    pattern: /^(\d+) merknad(?:er)? å lese$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'note' : 'notes'} to review`,
  },
  {
    pattern: /^(\d+) hentet før$/,
    replace: '$1 previously imported',
  },
  {
    pattern: /^Viser ([\d\s\u00a0]+) av ([\d\s\u00a0]+)\.$/,
    replace: 'Showing $1 of $2.',
  },
  {
    pattern:
      /^Leste (\d+) kontoer \(debet (.+), kredit (.+)\)\.$/,
    replace: 'Read $1 accounts (debit $2, credit $3).',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) filer\): (\d+) matcher eksisterende bilag, (\d+) lagres i dokumentarkivet, (\d+) hoppes over\.$/,
    replace:
      'Preview ($1 files): $2 match existing vouchers, $3 will be saved to the document archive, $4 skipped.',
  },
  {
    pattern:
      /^Ferdig \((\d+) filer\): (\d+) lagt på bilag, (\d+) arkivert i dokumentarkivet, (\d+) hoppet over\.$/,
    replace:
      'Done ($1 files): $2 attached to vouchers, $3 archived in the document archive, $4 skipped.',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) rader\): (\d+) klare, (\d+) duplikater, (\d+) feil\.$/,
    replace: 'Preview ($1 rows): $2 ready, $3 duplicates, $4 errors.',
  },
  {
    pattern:
      /^Ferdig \((\d+) rader\): (\d+) opprettet, (\d+) duplikater, (\d+) feil\.$/,
    replace: 'Done ($1 rows): $2 created, $3 duplicates, $4 errors.',
  },
  {
    pattern:
      /^Inngående balanse per 1\. januar (\d{4}) er ført fra før og blir stående\.$/,
    replace: 'Opening balance as of 1 January $1 is already posted and will remain unchanged.',
  },
  {
    pattern:
      /^Inngående balanse føres per 1\. januar (\d{4}) fra filen for (\d{4}), (\d+) linjer\. Den som er ført for (\d{4}) \(bilag (.+)\), reverseres\.$/,
    replace:
      'Opening balance will be posted as of 1 January $1 from the $2 file, $3 lines. The existing one for $4 (voucher $5) will be reversed.',
  },
  {
    pattern:
      /^Inngående balanse føres per 1\. januar (\d{4}) fra filen for (\d{4}), (\d+) linjer\.$/,
    replace: 'Opening balance will be posted as of 1 January $1 from the $2 file, $3 lines.',
  },
  {
    pattern:
      /^Filen for (\d{4}) har ingen saldoer per 1\. januar, så regnskapet starter på null\. Inngående balanse for (\d{4}) \(bilag (.+)\) reverseres\.$/,
    replace:
      'The file for $1 has no balances as of 1 January, so the books start at zero. The opening balance for $2 (voucher $3) will be reversed.',
  },
  {
    pattern:
      /^Filen for (\d{4}) har ingen saldoer per 1\. januar, så regnskapet starter på null\.$/,
    replace: 'The file for $1 has no balances as of 1 January, so the books start at zero.',
  },
  {
    pattern:
      /^Alt stemmer (.+): (\d+) kontoer, (\d+) kunder og leverandører og mva for (\d+) terminer er likt i begge programmene\.$/,
    replace:
      'Everything matches $1: $2 accounts, $3 customers and suppliers, and VAT across $4 periods match in both programs.',
  },
  {
    pattern:
      /^De to programmene skiller lag (.+): (\d+) kontoer, (\d+) kunder og leverandører og (\d+) mva-linjer er ulike\.$/,
    replace:
      'The two programs differ $1: $2 accounts, $3 customers and suppliers, and $4 VAT lines differ.',
  },
  {
    pattern:
      /^(.+) er ferdig i det gamle programmet, men åpent i Myntos\. Avslutt årene under Årsavslutning, eldste først\.$/,
    replace:
      '$1 is closed in the old program but open in Myntos. Close those years under Year-end closing, oldest first.',
  },
  {
    pattern:
      /^(\d+) terminer? er merket som sendt fra et annet program\. Du ser dem under Mva-melding, der merkingen også kan angres\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'period has' : 'periods have'} been marked as submitted from another program. You can view them under VAT return, where this can also be undone.`,
  },
  {
    pattern:
      /^«(.+)» ble gjenkjent som bilagsutskrift fra Tripletex og lagt i «Vedlegg fra Tripletex» under\.$/,
    replace:
      '"$1" was recognised as a Tripletex voucher printout and placed under "Attachments from Tripletex" below.',
  },
  {
    pattern:
      /^«(.+)» er en regnskapsfil, ikke en utskrift av bilag\. Den er lagt til regnskapsfilene over\.$/,
    replace:
      '"$1" is an accounting file, not a voucher printout. It has been added to the accounting files above.',
  },
  {
    pattern:
      /^«(.+)» er en utskrift av bilag, ikke en regnskapsfil\. Den er lagt i «Vedlegg fra (.+)» under\.$/,
    replace:
      '"$1" is a voucher printout, not an accounting file. It has been placed under "Attachments from $2" below.',
  },
  {
    pattern: /^«(.+)» er en kontoutskrift fra banken \(camt\.053\)\. Importer den under Bank\.$/,
    replace: '"$1" is a bank statement (camt.053). Import it under Bank.',
  },
  {
    pattern: /^«(.+)» er en EHF-faktura\. Importer den under Innkommende\.$/,
    replace: '"$1" is an EHF invoice. Import it under Inbox.',
  },
  {
    pattern: /^«(.+)» er en XML-fil, men ikke en SAF-T-fil\.$/,
    replace: '"$1" is an XML file, but not a SAF-T file.',
  },
  {
    pattern: /^«(.+)» er ikke en PDF\. Last opp utskriften av bilagene som PDF\.$/,
    replace: '"$1" is not a PDF. Upload the voucher printout as a PDF.',
  },
  {
    pattern:
      /^«(.+)» ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, Excel\/CSV eller PDF-utskrift\.$/,
    replace:
      '"$1" was not recognised as SAF-T, Tripletex CSV, SIE4, GBAT10, Excel/CSV, or a PDF printout.',
  },
  {
    pattern:
      /^Filene er fra (.+), så (.+) er valgt som programmet du kommer fra\.$/,
    replace: 'The files are from $1, so $2 has been selected as your previous program.',
  },
  {
    pattern: /^Slik tar du filene ut av (.+)$/,
    replace: 'How to export files from $1',
  },
  {
    pattern: /^Slik finner du eksportfilene i (.+)$/,
    replace: 'How to find the export files in $1',
  },
  {
    pattern:
      /^«(.+)» har ([\d\s\u00a0]+) dokument(?:er)? \((.+)\) som tas vare på i Myntos\.$/,
    replace: (_m, name, n, size) =>
      `"${name}" contains ${n} ${n.trim() === '1' ? 'document' : 'documents'} (${size}) that will be archived in Myntos.`,
  },
  {
    pattern: /^Ført ([\d\s\u00a0]+) bilag for (.+)\.$/,
    replace: 'Posted $1 vouchers for $2.',
  },
  {
    pattern:
      /^Filene(?: fra (.+?))? gir ([\d\s\u00a0]+) (?:nytt|nye) bilag for ([^.]+)\.(.*)$/,
    replace: (_m, sw, n, span, tail) => {
      const enTail = tail
        .replace(
          / Regnskapet i Myntos starter da i (\d{4}), ikke i (\d{4})\./,
          ' Your books in Myntos will then start in $1 instead of $2.',
        )
        .replace(
          / ([\d\s\u00a0]+) bilag er hentet før og hoppes over\./,
          ' $1 vouchers were previously imported and will be skipped.',
        );
      const count = n.trim();
      return `The files${sw ? ` from ${sw}` : ''} provide ${count} new ${count === '1' ? 'voucher' : 'vouchers'} for ${span}.${enTail}`;
    },
  },
  {
    pattern: /^Tok vare på ([\d\s\u00a0]+) dokument(?:er)? fra eksporten\.$/,
    replace: (_m, n) =>
      `Archived ${n} ${n.trim() === '1' ? 'document' : 'documents'} from the export.`,
  },
  {
    pattern: /^La ([\d\s\u00a0]+) vedlegg rett på bilagene\.$/,
    replace: (_m, n) => `Attached ${n} ${n.trim() === '1' ? 'file' : 'files'} straight onto vouchers.`,
  },
  {
    pattern: /^Laster opp … (.+) av (.+)\. Hold siden åpen til filen er oppe\.$/,
    replace: 'Uploading … $1 of $2. Keep this page open until the file finishes uploading.',
  },
];

const EXACT: Record<string, string> = {
  // =========================================================================
  // /anlegg/ — Fixed assets & depreciation
  // =========================================================================
  'Registrer varige driftsmidler (30 000 kr eller mer) og bokfør både regnskapsmessige og skattemessige avskrivninger.':
    'Register long-term fixed assets (NOK 30,000 or more) and post both accounting and tax depreciation.',
  'Hva hører hjemme i anleggsregisteret?': 'What belongs in the fixed asset register?',
  'Innkjøp som skal brukes i minst tre år og koster 30 000 kr eller mer, kostnadsføres ikke med en gang, men aktiveres i balansen og avskrives over levetiden og på sin saldogruppe.':
    'Purchases intended for use for at least three years and costing NOK 30,000 or more are not expensed immediately, but capitalised on the balance sheet and depreciated over their useful life and in their tax depreciation group.',
  'Henter anleggsregisteret …': 'Loading fixed asset register …',
  Driftsmidler: 'Fixed assets',
  'Registrer driftsmiddel': 'Register fixed asset',
  'Ingen driftsmidler er registrert ennå.': 'No fixed assets registered yet.',
  Driftsmiddel: 'Fixed asset',
  Regnskapsmetode: 'Accounting method',
  Avgang: 'Disposal',
  'Nytt driftsmiddel': 'New fixed asset',
  'Forhøyet sats': 'Increased rate',
  'Bare for bygg og anlegg (saldogruppe h).': 'Only for buildings and structures (depreciation group h).',
  Bygning: 'Building',
  'Tekniske installasjoner avskrives samlet for hver bygning.':
    'Technical installations are depreciated together for each building.',
  'Balansekontoen driftsmidlet står på, mellom 1000 og 1299.':
    'The balance sheet account holding the asset, between 1000 and 1299.',
  'Datoen du fikk det, ikke da det ble bestilt eller betalt.':
    'The date you received it, not when it was ordered or paid.',
  'Uten mva du får fradrag for.': 'Excluding deductible VAT.',
  'Offentlig tilskudd': 'Public grant',
  'Investeringstilskudd fra Innovasjon Norge, Enova, kommunen.':
    'Investment grants from Innovation Norway, Enova, or the municipality.',
  'Tilskuddet er skattefritt og trekkes ikke fra kostprisen (Innovasjon Norges tilskudd til faste anlegg i landbruket, eller distriktsrettet investeringsstøtte, i området for distriktsrettet investeringsstøtte).':
    'The grant is tax-exempt and is not deducted from cost price (Innovation Norway grants for fixed agricultural installations, or regional investment support in eligible areas).',
  'Levetid i år': 'Useful life in years',
  'Skattemessig verdi ved registerets start': 'Tax value at register start',
  'Regnskapsmessig avskrivningsmetode': 'Accounting depreciation method',
  'Skattemessig saldo (standard)': 'Tax declining-balance (default)',
  'Lineær månedlig avskrivning': 'Straight-line monthly depreciation',
  'Velg lineær månedlig avskrivning når driftsmidlet skal avskrives jevnt over levetiden i regnskapet (regnskapsloven § 5-3) uavhengig av skattemessig saldogruppe.':
    'Choose straight-line monthly depreciation when the asset should be depreciated evenly over its useful life in the financial accounts (Norwegian Accounting Act § 5-3), independent of its tax depreciation group.',
  'Levetid i måneder': 'Useful life in months',
  'For eksempel 36 måneder (3 år) eller 60 måneder (5 år).':
    'For example 36 months (3 years) or 60 months (5 years).',
  'Utrangeringsverdi (restverdi)': 'Salvage value (residual value)',
  'Forventet verdi ved slutten av levetiden. Standard er 0,00 kr.':
    'Expected value at the end of its useful life. Default is NOK 0.00.',
  'Startdato for regnskapsmessig avskrivning (valgfritt)':
    'Start date for accounting depreciation (optional)',
  'La feltet stå tomt for å starte fra leveringsdatoen.':
    'Leave blank to start from the delivery date.',
  'Solgt, tatt ut privat eller kassert. Pengene fører du der de kom inn, som «Salg av driftsmiddel»; her sier du fra til saldoen. Ved uttak er beløpet markedsverdien, og ved kassering 0.':
    'Sold, withdrawn privately, or scrapped. Record any proceeds where they arrived as "Sale of fixed asset"; here you update the depreciation pool. For private withdrawal use market value, and for scrapping enter 0.',
  Salgssum: 'Sale proceeds',
  'Registrer avgang': 'Record disposal',
  Nedskrivning: 'Write-down',
  'Ved varig verdifall føres nedskrivning debet konto 6050 og kredit anleggskontoen i journal AVSKR (regnskapsloven § 5-3). Skattemessig saldo endres ikke, og forskjellen vises automatisk under midlertidige forskjeller.':
    'For permanent impairment, a write-down is posted debit account 6050 and credit the fixed asset account in journal AVSKR (Norwegian Accounting Act § 5-3). The tax declining-balance pool is unchanged, and the difference appears automatically under temporary differences.',
  'Dato for nedskrivning': 'Write-down date',
  Nedskrivningsbeløp: 'Write-down amount',
  'Må være større enn 0 og kan ikke overstige bokført verdi.':
    'Must be greater than 0 and cannot exceed the book value.',
  'Årsak til verdifallet (påkrevd)': 'Reason for impairment (required)',
  'Beskriv grunnlaget for nedskrivningen': 'Describe the basis for the write-down',
  'Før nedskrivning': 'Post write-down',
  'Inngående saldo': 'Opening balance',
  'Kom selskapet fra et annet program, tar du med saldoene for saldogruppe a til d og j og gevinst- og tapskontoen. Tallene står i kolonnen «utgående saldo» i saldospesifikasjonen i fjorårets skattemelding. Driftsmidler i gruppe e til i får sin verdi hver for seg.':
    'If the company moved from another program, bring over the opening balances for depreciation groups a to d and j and the gain and loss account. The figures appear in the "closing balance" column of the depreciation schedule in last year\'s tax return. Assets in groups e to i each carry their own balance.',
  'Gjelder fra år': 'Effective from year',
  'Lagre inngående saldo': 'Save opening balance',
  'Myntos foreslår det høyeste loven tillater. Du kan avskrive mindre, også ingenting; da blir saldoen neste år større. Skriv beløpet i kolonnen «Årets avskrivning» og trykk «Kontroller».':
    'Myntos suggests the maximum allowed by law. You may depreciate less, or nothing at all; next year\'s opening balance will then be higher. Enter the amount in the "This year\'s depreciation" column and click "Validate".',
  'Årets avskrivning': "This year's depreciation",
  'Registeret har ingen saldo for året.': 'The register has no balance for this year.',
  'Dette blir ført per 31. desember': 'This will be posted as of 31 December',
  'Reverser avskrivningene': 'Reverse depreciation',
  'Du kan se registeret, men det er medlemmer med skrivetilgang som fører avskrivningene.':
    'You can view the register, but members with write access must post depreciation.',
  'Månedlig regnskapsmessig avskrivning': 'Monthly accounting depreciation',
  'Forhåndsvis og før månedlig lineær avskrivning for driftsmidler med metoden «Lineær månedlig avskrivning». Hver måned føres som ett samlet bilag per siste dag i måneden.':
    'Preview and post monthly straight-line depreciation for assets using "Straight-line monthly depreciation". Each month is posted as a single combined voucher dated the last day of the month.',
  'Ingen driftsmidler har lineær månedlig avskrivning i denne måneden.':
    'No fixed assets have straight-line monthly depreciation in this month.',
  'Kostnad / Anlegg': 'Expense / Asset',
  'Gjenst. mnd': 'Rem. mo',
  'Verdi før': 'Value before',
  'Verdi etter': 'Value after',
  'Før månedlig avskrivning': 'Post monthly depreciation',
  'Regnskapsmessige og skattemessige forskjeller': 'Accounting and tax differences',
  'Sammenligning mellom bokført regnskapsmessig verdi og skattemessig saldoverdi per 31.12. Positiv forskjell gir grunnlag for utsatt skatt; negativ forskjell gir grunnlag for utsatt skattefordel.':
    'Comparison between accounting book value and tax declining-balance value as of 31 Dec. A positive difference gives rise to a deferred tax liability; a negative difference gives rise to a deferred tax asset.',
  'Ingen driftsmidler å sammenligne for dette året.': 'No fixed assets to compare for this year.',
  Gruppe: 'Group',
  'Regnskapsm. verdi': 'Book value',
  'Skattem. verdi': 'Tax value',
  'Midlertidig forskjell': 'Temporary difference',
  'Regnsk. avskr.': 'Acct. depr.',
  'Skattem. avskr.': 'Tax depr.',
  'Førte nedskrivninger i året': 'Posted write-downs this year',

  // /anlegg/ dynamic JS strings
  'Du må oppgi en skriftlig begrunnelse for å reversere nedskrivningen.':
    'You must provide a written reason to reverse the write-down.',
  'Et av beløpene kan ikke leses.': 'One of the amounts cannot be read.',
  'Fører avskrivningene …': 'Posting depreciation …',
  'Ingen bestemt bygning': 'No specific building',
  'Inngående saldo er lagret.': 'Opening balance saved.',
  'Klar til føring': 'Ready to post',
  'Lineær mnd.': 'Linear mo.',
  'Lineær månedlig': 'Straight-line monthly',
  'Skattemessig saldo': 'Tax declining-balance',
  'Skattemessig saldo bygger på årets forslag (ikke ført ennå).':
    "Tax declining-balance is based on this year's proposal (not yet posted).",
  'Vi fikk ikke ført avskrivningene.': 'Could not post depreciation.',
  'Vi fikk ikke ført den månedlige avskrivningen.': 'Could not post monthly depreciation.',
  'Vi fikk ikke ført nedskrivningen.': 'Could not post the write-down.',
  'Vi fikk ikke hentet forhåndsvisning av månedlig avskrivning.':
    'Could not load monthly depreciation preview.',
  'Vi fikk ikke lagret inngående saldo.': 'Could not save the opening balance.',
  'Vi fikk ikke reversert den månedlige avskrivningen.':
    'Could not reverse monthly depreciation.',
  ført: 'posted',
  'Angre avgang': 'Undo disposal',
  'Gevinst- og tapskonto': 'Gain and loss account',
  'Kontroller feltene for nedskrivningen.': 'Check the write-down fields.',
  'Kostprisen kan ikke leses.': 'The cost price cannot be read.',
  'Oppgi datoen driftsmidlet gikk ut.': 'Enter the disposal date.',
  'Regnskapsmessige og skattemessige verdier stemmer overens.':
    'Accounting and tax values match.',
  'Rett avskrivningene': 'Correct depreciation',
  'Reverser nedskrivning': 'Reverse write-down',
  'Salgssummen kan ikke leses.': 'The sale proceeds cannot be read.',
  'Tilskuddet kan ikke leses.': 'The grant amount cannot be read.',
  'Utrangeringsverdien kan ikke leses.': 'The salvage value cannot be read.',
  'Vanlig sats': 'Standard rate',
  'Verdien ved registerets start kan ikke leses.': 'The opening value cannot be read.',
  'Vi fikk ikke angret avgangen.': 'Could not undo the disposal.',
  'Vi fikk ikke hentet anleggsregisteret.': 'Could not load the fixed asset register.',
  'Vi fikk ikke hentet avskrivningene.': 'Could not load depreciation.',
  'Vi fikk ikke hentet midlertidige forskjeller.': 'Could not load temporary differences.',
  'Vi fikk ikke kontrollert avskrivningene.': 'Could not validate depreciation.',
  'Vi fikk ikke lagret driftsmidlet.': 'Could not save the fixed asset.',
  'Vi fikk ikke registrert avgangen.': 'Could not record the disposal.',
  'Vi fikk ikke reversert avskrivningene.': 'Could not reverse depreciation.',
  'Vi fikk ikke reversert nedskrivningen.': 'Could not reverse the write-down.',
  'Vi fikk ikke slettet driftsmidlet.': 'Could not delete the fixed asset.',
  'Oppgi dato for nedskrivningen.': 'Enter a date for the write-down.',
  'Oppgi et gyldig nedskrivningsbeløp større enn null.':
    'Enter a valid write-down amount greater than zero.',
  'Oppgi en skriftlig årsak til verdifallet (regnskapsloven § 5-3).':
    'Enter a written reason for the impairment (Norwegian Accounting Act § 5-3).',
  'Ingen midlertidig forskjell': 'No temporary difference',
  'Skattepliktig forskjell (grunnlag for utsatt skatt)':
    'Taxable temporary difference (deferred tax liability basis)',
  'Fradragsberettiget forskjell (grunnlag for utsatt skattefordel)':
    'Deductible temporary difference (deferred tax asset basis)',
  Nedskriv: 'Write down',

  // =========================================================================
  // /avdelinger/ — Departments, projects & branches
  // =========================================================================
  'Opprett avdelinger, prosjekter eller driftsgrener for å se resultat og nøkkeltall per del av virksomheten.':
    'Create departments, projects, or branches to track profit and loss and key figures for each part of the business.',
  'Henter avdelinger og prosjekter …': 'Loading departments and projects …',
  'Resultat per måned': 'Profit & loss by month',
  'Inntekter og kostnader uten mva. Inngående balanse og årsavslutningen er holdt utenfor; alt annet som er ført i året er med, også bilag hentet fra et annet program og tilbakeføringer.':
    'Revenue and expenses excl. VAT. Opening balances and year-end closing are excluded; everything else posted during the year is included, including imported vouchers and reversals.',
  'Ingen avdelinger, prosjekter eller driftsgrener ennå':
    'No departments, projects, or branches yet',
  'Driftsgrener fra NIBIO': 'Farm enterprises from NIBIO',
  'Kodene fra Landbrukets kodesystem, som gårdsregnskap og landbruksrådgivere bruker. Kryss av for det gården driver med. Navnene kan endres etterpå.':
    'Codes from the Norwegian Agricultural Coding System used in farm accounting and by agricultural advisers. Tick what the farm operates. Names can be changed afterwards.',
  'Legg til valgte': 'Add selected',
  'Sett opp': 'Set up',
  'Koden står i SAF-T-filen og kan ikke endres. En verdi det er ført på kan ikke slettes, bare deaktiveres: da tilbys den ikke i nye føringer, men står på bilagene som har den.':
    'The code is exported in the SAF-T file and cannot be changed. A value with posted entries cannot be deleted, only disabled: it will no longer be offered on new entries, but remains on existing vouchers.',
  'Ny dimensjon': 'New dimension',
  'Hva vil du sortere etter?': 'What do you want to track by?',
  KUNDETYPE: 'CUSTTYPE',
  'Inntil ni bokstaver eller tall.': 'Up to nine letters or digits.',
  'Legg til dimensjon': 'Add dimension',
  'Bare en administrator eller eier kan sette opp avdelinger, prosjekter og driftsgrener.':
    'Only an administrator or owner can set up departments, projects, and branches.',

  // /avdelinger/ dynamic JS strings
  'Deaktivert. Den tilbys ikke i nye føringer.':
    'Disabled. It will not be offered in new entries.',
  'Deaktivert. Ingen av verdiene tilbys i nye føringer.':
    'Disabled. None of its values will be offered in new entries.',
  'Sett opp en avdeling eller et prosjekt under, og legg til verdiene. Så kan du velge dem når du fører.':
    'Set up a department or project below and add its values. You can then select them when posting.',
  'Velg driftsgrenene gården har fra NIBIOs liste under, eller sett opp avdelinger og prosjekter selv.':
    'Select your farm enterprises from the NIBIO list below, or set up departments and projects yourself.',
  'Slettet.': 'Deleted.',
  '(lagt til)': '(added)',
  'Ble ikke lagret.': 'Could not be saved.',
  'Ble ikke lagt til.': 'Could not be added.',
  'En administrator eller eier kan sette dem opp.': 'An administrator or owner can set them up.',
  'Endre navn': 'Rename',
  'Ikke brukt': 'Unused',
  'Kryss av for minst en.': 'Select at least one.',
  'Lagt til.': 'Added.',
  'Lagt til. Legg til verdiene under den.': 'Added. Add its values underneath.',
  'Noe annet': 'Something else',
  'Vi fikk ikke hentet avdelingene.': 'Could not load departments.',
  'Vi fikk ikke hentet resultatet.': 'Could not load profit and loss.',
  Driftsgrener: 'Branches',
  Brukt: 'Used',
  Deaktivert: 'Disabled',

  // =========================================================================
  // /avstemming/ — Reconciliation & tax settlement
  // =========================================================================
  'Avstemming og skatteoppgjør | Myntos': 'Reconciliation and tax settlement | Myntos',
  'Årsoppgjør og kontroll': 'Year-end & controls',
  Kontrollområder: 'Control areas',
  'Forskuddsskatt og skatteoppgjør': 'Advance tax and tax settlement',
  'Avstem hovedboken mot bank, reskontro, mva, a-melding og skatt, og last ned avstemmingspakke for revisor.':
    'Reconcile the general ledger against bank, sub-ledgers, VAT, A-melding, and tax, and download an auditor reconciliation package.',
  'Kjører avstemming …': 'Running reconciliation …',
  'Utvalg for avstemming': 'Reconciliation scope',
  'Avstemmingsdato (til og med)': 'Reconciliation date (through)',
  'Hent åpne krav fra Skatteetaten (krever systembruker)':
    'Fetch open claims from Skatteetaten (requires system user)',
  'Oppdater avstemming': 'Refresh reconciliation',
  'Last ned avstemmingspakke (ZIP)': 'Download reconciliation package (ZIP)',
  'ZIP-pakken inneholder PDF-sammendrag, 5 CSV-filer tilpasset norsk Excel (oversikt, bankavvik, åpne kunder, åpne leverandører, skatt og mva) og':
    'The ZIP package contains a PDF summary, 5 CSV files formatted for Norwegian Excel (overview, bank discrepancies, open customers, open suppliers, tax and VAT), and',
  'med SHA-256-sjekksummer.': 'with SHA-256 checksums.',
  'Avstemmingsstatus (': 'Reconciliation status (',
  'Oppsummering av avstemming': 'Reconciliation summary',
  Avvik: 'Discrepancy',
  'Mangler grunnlag': 'Missing basis',
  'Ikke relevant': 'Not applicable',
  'Før betaling av forskuddsskatt eller sluttavregning fra Skatteetaten som uforanderlige, mva-frie bilag i journalen':
    'Post advance tax payments or final tax settlements from Skatteetaten as immutable, VAT-free vouchers in the journal',
  'Konto 2500 (Avsatt / betalbar skatt)': 'Account 2500 (Accrued / payable tax)',
  'Konto 2540 (Betalt forskuddsskatt)': 'Account 2540 (Advance tax paid)',
  'Netto skyldig skatt (2500 minus 2540)': 'Net tax payable (2500 minus 2540)',
  'Du har lesetilgang her. Du kan forhåndsvise både forskuddsskatt og skatteoppgjør, men må ha skrivetilgang til regnskapet for å bokføre bilag.':
    'You have read-only access here. You can preview both advance tax and tax settlements, but need write access to the ledger to post vouchers.',
  'Bokfør forskuddsskatt': 'Post advance tax',
  'Termin (valgfritt)': 'Instalment (optional)',
  'Ingen termin angitt': 'No instalment specified',
  '1. termin': '1st instalment',
  '2. termin': '2nd instalment',
  '3. termin': '3rd instalment',
  '4. termin': '4th instalment',
  'F.eks. Forskuddsskatt 2026, 1. termin': 'E.g. Advance tax 2026, 1st instalment',
  'Forhåndsvisning av bilag': 'Voucher preview',
  'Bokfør skatteoppgjør': 'Post tax settlement',
  'Avstemmer fastsatt skatt fra skatteoppgjøret mot tidligere avsatt skatt (2500) og betalt forskuddsskatt (2540). Eventuell korreksjon føres på 8300, og renter på 8050 eller 8150.':
    'Reconciles assessed tax from the tax settlement against previously accrued tax (2500) and paid advance tax (2540). Any adjustment is posted to 8300, and interest to 8050 or 8150.',
  'Fastsatt skatt (kr)': 'Assessed tax (NOK)',
  'Renter (kr, valgfritt)': 'Interest (NOK, optional)',
  'Positivt beløp = skattefri rentegodtgjørelse (8050, sktl. § 5-15). Negativt beløp = ikke fradragsberettiget rentetillegg (8150, sktl. § 6-15).':
    'Positive amount = tax-free interest credit (8050, Tax Act § 5-15). Negative amount = non-deductible interest surcharge (8150, Tax Act § 6-15).',
  'Betalt forskuddsskatt, 2540 (valgfritt)': 'Advance tax paid, 2540 (optional)',
  'Hentes fra konto 2540': 'Fetched from account 2540',
  'La feltet stå tomt for å bruke dagens saldo på konto 2540.':
    'Leave blank to use the current balance on account 2540.',
  'Tidligere avsatt skatt, 2500 (valgfritt)': 'Previously accrued tax, 2500 (optional)',
  'Hentes fra konto 2500': 'Fetched from account 2500',
  'La feltet stå tomt for å bruke dagens saldo på konto 2500.':
    'Leave blank to use the current balance on account 2500.',
  'Oppgjørsretning (valgfri kontroll)': 'Settlement direction (optional check)',
  'Beregn automatisk': 'Calculate automatically',
  'Restskatt å betale': 'Additional tax payable',
  'Skatt til gode': 'Tax refund due',
  'Går i null (oppgjort)': 'Balances to zero (settled)',
  'F.eks. Skatteoppgjør 2025': 'E.g. Tax settlement 2025',
  'Før betaling eller utbetaling direkte mot konto 1920 Bank i samme bilag':
    'Post payment or refund directly against account 1920 Bank in the same voucher',
  'Forhåndsvis skatteoppgjør': 'Preview tax settlement',

  // /avstemming/ dynamic JS strings
  'Aksjeselskap (AS): betaling av forskuddsskatt føres som Debet 2540 Forskuddsskatt / Kredit 1920 Bank og avregnes når skatteoppgjøret kommer.':
    'Limited company (AS): advance tax payment is posted as Debit 2540 Advance tax / Credit 1920 Bank and settled when the tax assessment arrives.',
  'Enkeltpersonforetak (ENK): personlig forskuddsskatt er en privat kostnad, aldri en driftskostnad. Betaling fra bedriftskonto føres som Debet 2060 Privatuttak / Kredit 1920 Bank.':
    'Sole proprietorship (ENK): personal advance tax is a private cost, never a business expense. Payment from the business account is posted as Debit 2060 Private drawings / Credit 1920 Bank.',
  'For enkeltpersonforetak (ENK) er personlig forskuddsskatt en privat kostnad og aldri en fradragsberettiget driftskostnad. Betaling fra bedriftskonto føres derfor som privatuttak (Debet 2060 / Kredit 1920).':
    'For sole proprietorships (ENK), personal advance tax is a private cost and never a deductible business expense. Payment from the business account is therefore posted as private drawings (Debit 2060 / Credit 1920).',
  'For aksjeselskap føres betalt forskuddsskatt mot balansekonto 2540 Forskuddsskatt (Debet 2540 / Kredit 1920) frem til skatteoppgjøret gjøres opp.':
    'For limited companies (AS), paid advance tax is posted to balance sheet account 2540 Advance tax (Debit 2540 / Credit 1920) until the final tax assessment is settled.',
  'Betalt forskuddsskatt må være et gyldig beløp på 0 eller mer.':
    'Advance tax paid must be a valid amount of 0 or more.',
  'Fastsatt skatt må være 0 eller høyere.': 'Assessed tax must be 0 or higher.',
  'Forhåndsvisning klar. Kontroller linjene før du bokfører.':
    'Preview ready. Review the lines before posting.',
  'Oppgi et gyldig inntektsår.': 'Enter a valid income year.',
  'Oppgi et gyldig regnskapsår mellom 2000 og 2100.':
    'Enter a valid financial year between 2000 and 2100.',
  'Oppgi et positivt beløp for forskuddsskatten.':
    'Enter a positive amount for advance tax.',
  'Oppgi oppgjørsdato.': 'Enter a settlement date.',
  'Oppgi betalingsdato.': 'Enter a payment date.',
  'Renter må oppgis som et gyldig kronebeløp (positivt eller negativt).':
    'Interest must be entered as a valid NOK amount (positive or negative).',
  'Tidligere avsatt skatt må være et gyldig beløp på 0 eller mer.':
    'Previously accrued tax must be a valid amount of 0 or more.',
  'Vi fikk ikke beregnet skatteoppgjøret.': 'Could not calculate the tax settlement.',
  'Vi fikk ikke bokført forskuddsskatten.': 'Could not post the advance tax.',
  'Vi fikk ikke bokført skatteoppgjøret.': 'Could not post the tax settlement.',
  'Vi fikk ikke forhåndsvist forskuddsskatten.': 'Could not preview the advance tax.',
  'Vi fikk ikke åpnet avstemmingssiden.': 'Could not open the reconciliation page.',
  'Vi fikk ikke hentet avstemmingen.': 'Could not load the reconciliation.',
  'Alle relevante områder er avstemt per valgt dato.':
    'All relevant areas are reconciled as of the selected date.',
  'Fastsatt skatt': 'Assessed tax',
  'Ingen kontoer': 'No accounts',
  'Korreksjon (8300)': 'Adjustment (8300)',
  'Netto restskatt / til gode': 'Net tax payable / refundable',
  'Renter (8050/8150)': 'Interest (8050/8150)',
  Konkurs: 'Bankrupt',
  Slettet: 'Deleted',
  Tvangsavvikling: 'Compulsory liquidation',
  'Under avvikling': 'Under liquidation',
  'Ikke mva-reg.': 'Not VAT-reg.',
  'Kritisk varsel': 'Critical alert',
  Varsel: 'Warning',
  'OK i Brreg': 'OK in Brreg',
  'Ikke funnet': 'Not found',
  'Uten orgnr': 'No org. no.',
  'Brreg utilgjengelig': 'Brreg unavailable',

  // =========================================================================
  // /bilag/ — Vouchers / general journal
  // =========================================================================
  'Alt som er ført i regnskapet, med bilagslinjer og kontobevegelser. Velg en konto for å se saldo og historikk.':
    'Everything posted in the books, with voucher lines and account movements. Select an account to view its balance and history.',
  'Henter bilag …': 'Loading vouchers …',
  Januar: 'January',
  Februar: 'February',
  Mars: 'March',
  April: 'April',
  Juni: 'June',
  Juli: 'July',
  August: 'August',
  September: 'September',
  Oktober: 'October',
  November: 'November',
  Desember: 'December',
  'Ført fra': 'Posted from',
  'For eksempel 1920': 'For example 1920',
  'Tekst eller bilagsnummer': 'Text or voucher number',
  'Bare bilag med dokument': 'Only vouchers with documents',
  'Inn og ut av banken (1920)': 'In and out of the bank (1920)',
  'Ingen bilag i utvalget.': 'No vouchers match this filter.',
  'Vis flere': 'Show more',

  // /bilag/ dynamic JS strings
  'Du har ikke tilgang til å lese regnskapet.': 'You do not have permission to view the ledger.',
  'Mva-oppgjør': 'VAT settlement',
  'Tidligere program': 'Previous program',
  '1 dokument': '1 document',
  'Vi fikk ikke hentet bilagene.': 'Could not load vouchers.',
  'Vi fikk ikke hentet selskapet.': 'Could not load the company.',
  Bilagslinjer: 'Voucher lines',
  Posteringer: 'Postings',
  Journal: 'Journal',

  // =========================================================================
  // /inngaende-balanse/ — Opening balance
  // =========================================================================
  'Før inngående saldoer ved årsskiftet fra SAF-T eller saldobalanse, så bank, reskontro og egenkapital stemmer fra dag en.':
    'Post opening balances at the turn of the year from SAF-T or a trial balance, so bank, sub-ledgers, and equity match from day one.',
  'Henter inngående balanse …': 'Loading opening balance …',
  'Flytter du fra et annet regnskapsprogram?': 'Moving from another accounting program?',
  'Last opp eksportfilene (SAF-T, Tripletex Årsregnskap, SIE4, Excel/CSV m.m.) under «Hent regnskapet fra et annet program» i stedet. Myntos fører inngående balanse fra det første året, og bilagene for hvert år, samlet på en gang.':
    'Upload your export files (SAF-T, Tripletex Annual Accounts, SIE4, Excel/CSV, etc.) under "Import your books from another program" instead. Myntos posts the opening balance for the first year and all vouchers for each year together in one go.',
  'Ført inngående balanse': 'Posted opening balance',
  'Kunde/leverandør': 'Customer/supplier',
  'Rett inngående balanse': 'Correct opening balance',
  'En ført balanse endres ikke. Retting reverserer den og fører den nye i samme operasjon, så begge står i regnskapet med lenke mellom seg.':
    'A posted opening balance is never overwritten. Correcting reverses it and posts the new one in the same operation, so both remain in the ledger linked to each other.',
  'Saldoer per 1. januar': 'Balances as of 1 January',
  'Last inn SAF-T-fil eller saldobalanse': 'Load SAF-T file or trial balance',
  'SAF-T-filen (XML eller ZIP) for året du starter i Myntos, eller for hele året før, eller saldobalansen etter årsoppgjøret (CSV eller Excel .xlsx). Myntos leser kontoene, saldoene og kundene og leverandørene med åpne poster, og fyller inn skjemaet under. Ingenting føres før du har kontrollert det.':
    'The SAF-T file (XML or ZIP) for the year you start in Myntos, or for the entire previous year, or the post-closing trial balance (CSV or Excel .xlsx). Myntos reads the accounts, balances, and customers and suppliers with open items and fills in the form below. Nothing is posted until you review it.',
  'Dette mangler i Myntos før balansen kan føres':
    'Missing in Myntos before the opening balance can be posted',
  'Legg til kontoer og parter': 'Add accounts and parties',
  'Bare en administrator eller eier kan legge til kontoer i kontoplanen.':
    'Only an administrator or owner can add accounts to the chart of accounts.',
  'Kunder og leverandører med åpne poster føres som en linje per faktura på 1500 og 2400, med parten valgt. Mva som ikke var gjort opp ved årsskiftet føres på 2740.':
    'Customers and suppliers with open items are entered as one line per invoice on 1500 and 2400, with the party selected. Unsettled VAT at year-end is posted to 2740.',
  'Før inngående balanse': 'Post opening balance',

  // /inngaende-balanse/ dynamic JS strings
  'Rettet balanse': 'Corrected balance',
  'Rettet inngående balanse per 1. januar': 'Corrected opening balance as of 1 January',
  'Reversere den førte inngående balansen? Den blir stående i regnskapet med en reversering.':
    'Reverse the posted opening balance? It will remain in the ledger alongside a reversal.',
  'Vi fikk ikke ført balansen.': 'Could not post the opening balance.',
  'Vi fikk ikke kontrollert balansen.': 'Could not validate the opening balance.',
  'Vi fikk ikke lagt til alt.': 'Could not add everything.',
  'Vi fikk ikke lest filen.': 'Could not read the file.',
  'Vi fikk ikke reversert balansen.': 'Could not reverse the opening balance.',
  '(mangler konto)': '(missing account)',
  '(ukjent konto)': '(unknown account)',
  inngående: 'opening',
  utgående: 'closing',
  leverandør: 'supplier',
  kunde: 'customer',

  // =========================================================================
  // /kontantstrom/ — Cash flow & payments register
  // =========================================================================
  'Henter registeret …': 'Loading register …',
  'Tips:': 'Tip:',
  'Du kan også sende fakturaer og kvitteringer til':
    'You can also email invoices and receipts to',
  ', så dukker de opp under': ', and they will appear under',
  'Registrer en betaling': 'Record a payment',
  'Vis i registeret': 'View in register',
  'Spurt av KI': 'Asked by AI',
  'Skriv et annet svar': 'Write a different answer',
  'Velg fil, eller lim inn bilde i feltet': 'Choose a file, or paste an image into the field',
  'Legg ved bilag': 'Attach receipt',
  'Last opp faktura, kvittering eller skjermbilder':
    'Upload invoice, receipt, or screenshots',
  'Dra filene hit, velg dem, eller lim inn bilder i boksen over. PDF og bilder, så mange som bilaget trenger.':
    'Drop files here, choose them, or paste images in the box above. PDFs and images, as many as the voucher needs.',
  'Ta bilde av kvitteringen': 'Take a photo of the receipt',
  'Legg til flere filer': 'Add more files',
  'Fjern alle': 'Remove all',
  'Leser bilaget …': 'Reading receipt …',
  'Tolker beskrivelsen …': 'Interpreting description …',
  'Fyll ut med KI': 'Fill in with AI',
  'Mangler bilag': 'Missing receipt or invoice',
  'Legg ved kvittering eller faktura før du bokfører, så regnskapet har lovpålagt dokumentasjon.':
    'Attach a receipt or invoice before posting so the books have legally required documentation.',
  'Bokfør uten bilag likevel': 'Post without document anyway',
  'Etter bokføringsloven krever kjøp, utgifter og salg dokumentasjon (kvittering eller faktura). Legg ved bilaget før du bokfører.':
    'Under the Norwegian Bookkeeping Act, purchases, expenses, and sales require documentation (a receipt or invoice). Attach the document before posting.',
  'Fyll inn detaljer manuelt': 'Enter details manually',
  'Ingen bilag? Fyll inn manuelt': 'No receipt? Enter manually',
  'Penger inn': 'Money in',
  'Penger ut': 'Money out',
  'Hva gjaldt det?': 'What was it for?',
  'Del opp i flere linjer': 'Split into multiple lines',
  'For et oppgjør med trekk, en utbetaling minus gebyr eller en kvittering med to mva-satser.':
    'For a settlement with deductions, a payout minus fees, or a receipt with two VAT rates.',
  'En linje per post på bilaget, med beløpet inkludert mva slik det står. Penger inn legges til, penger ut trekkes fra.':
    'One line per item on the receipt, with amounts incl. VAT as shown. Money in is added; money out is subtracted.',
  'Tilbake til en linje': 'Back to single line',
  'Skriv et navn, eller velg fra lista': 'Type a name, or choose from the list',
  'Vis motpartene dine': 'Show your counterparties',
  'Føringen går fint uten.': 'You can post without one.',
  'Se motpartene dine': 'View your counterparties',
  'Foreslått ut fra typen. Endre hvis fakturaen sier noe annet.':
    'Suggested from the type. Change if the invoice specifies otherwise.',
  'Typen fører hit. Kontoene du har lagt til i':
    'This type posts here. Accounts you have added in',
  'kan velges i stedet.': 'can be selected instead.',
  Kontant: 'Cash',
  'Rollen din i denne organisasjonen lar deg se registeret, men ikke føre i det.':
    'Your role in this organisation lets you view the register, but not record entries in it.',
  'Henter tall …': 'Loading figures …',
  'Kasse og bank': 'Cash and bank',
  'Hvorfor kan ingenting slettes?': 'Why can nothing be deleted?',
  'En betaling bokføres med en gang og kan ikke endres eller slettes, slik bokføringsloven krever.':
    'A payment is posted immediately and cannot be altered or deleted, as required by the Norwegian Bookkeeping Act.',
  'gjør derfor to ting når du lagrer: motposterer den opprinnelige føringen og legger inn den rettede. Alle tre bilagene blir stående i regnskapet, men registeret viser dem som en linje: den som gjelder nå. Trekanten foran datoen henter fram de to eldre.':
    'therefore does two things when you save: it reverses the original entry and posts the corrected one. All three vouchers remain in the ledger, but the register shows them as a single row: the current one. The triangle next to the date reveals the two earlier ones.',
  'er for betalinger som ikke skulle vært ført i det hele tatt.':
    'is for payments that should not have been recorded at all.',
  Bilagsfil: 'Supporting file',
  'Ingen føringer ennå. Registrer den første betalingen i skjemaet.':
    'No entries yet. Record your first payment in the form.',

  // /kontantstrom/ dynamic JS strings
  '(anslått til gode)': '(estimated refund)',
  '(anslått å betale)': '(estimated payable)',
  'Beløpet i kroner, for eksempel 1 250,00': 'Amount in NOK, for example 1,250.00',
  'Registrer inntekt': 'Record income',
  'Lagrer endringene …': 'Saving changes …',
  'Fører inntekten …': 'Recording income …',
  'Fører betalingen …': 'Recording payment …',
  '1 bilagsfil lagret': '1 supporting file saved',
  'En føring mangler': '1 entry missing receipt',
  'Et oppdelt bilag trenger minst to linjer.': 'A split entry needs at least two lines.',
  'Foreslått av KI': 'Suggested by AI',
  'Din tekst': 'Your text',
  'Ditt svar': 'Your answer',
  'Fra bilaget': 'From the receipt',
  'Fra mva-meldingen': 'From the VAT return',
  'Fylt ut fra beskrivelsen din. Kontroller feltene og legg gjerne ved bilag før du fører.':
    'Filled in from your description. Check the fields and attach a receipt before recording.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag. Sett datoen til dagen pengene kom inn på kontoen.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached. Set the date to the day the money arrived in your account.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag. Sett datoen til dagen pengene gikk fra kontoen.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached. Set the date to the day the money left your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved kvitteringen fra banken. Sett datoen til dagen pengene kom inn på kontoen.':
    'Filled in from the VAT return. The receipt was not fetched, so attach your bank receipt. Set the date to the day the money arrived in your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved kvitteringen fra banken. Sett datoen til dagen pengene gikk fra kontoen.':
    'Filled in from the VAT return. The receipt was not fetched, so attach your bank receipt. Set the date to the day the money left your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved':
    'Filled in from the VAT return. The receipt was not fetched, so attach',
  'kvitteringen fra banken.': 'the receipt from your bank.',
  'Føringen er lagret, men registeret under ble ikke oppdatert. Last siden på nytt.':
    'The entry was saved, but the register below did not refresh. Reload the page.',
  'Ført av': 'Recorded by',
  'Hva gjaldt linjen?': 'What was this line for?',
  'Ingen registrerte motparter ennå. Skriv navnet, så lagres det når du fører.':
    'No counterparties registered yet. Type a name and it will be saved when you record.',
  'Ingen registrerte motparter passer. Navnet lagres som ny motpart når du fører.':
    'No registered counterparties match. The name will be saved as a new counterparty when you record.',
  'KI er ikke brukt på dette bilaget, så feltene er fylt ut av vår egen lesing av PDF-en. Er KI slått av for selskapet, kan du slå det på igjen under KI.':
    'AI was not used on this receipt, so the fields were populated by our built-in PDF reader. If AI is turned off for the company, you can re-enable it under AI.',
  'KI er ikke brukt på dette bilaget, så feltene er fylt ut av vår egen lesing av':
    'AI was not used on this receipt, so the fields were populated by our built-in reader of',
  'PDF-en. Er KI slått av for selskapet, kan du slå det på igjen under KI.':
    'the PDF. If AI is turned off for the company, you can re-enable it under AI.',
  'Kreditnota til en kunde': 'Credit note to a customer',
  'Laster opp dokumentet …': 'Uploading document …',
  'Legg dem ved på nytt fra registeret under.': 'Attach them again from the register below.',
  'Linjene går i null. Et bilag må flytte penger inn eller ut.':
    'The lines net to zero. A payment entry must move money in or out.',
  'Motposteringen feilet.': 'Reversal failed.',
  'Ny motpart. Navnet lagres når du fører.': 'New counterparty. The name is saved when you record.',
  'Oppdaterer forslaget med beskrivelsen din …': 'Updating suggestion with your description …',
  'Oppdaterer forslaget med svarene dine …': 'Updating suggestion with your answers …',
  'Penger tilbake på et kjøp': 'Refund on a purchase',
  'Regnet om': 'Converted',
  'Regnskapet viser da alle tre.': 'The ledger will then show all three.',
  'Sammensatt bilag': 'Split entry',
  'Selskapet var ikke mva-registrert på denne datoen, så hele beløpet føres uten mva (kode 0).':
    'The company was not VAT-registered on this date, so the full amount is posted without VAT (code 0).',
  'Sender svarene dine til den nye lesingen …': 'Sending your answers for a fresh reading …',
  'Sett datoen til dagen pengene gikk fra kontoen.':
    'Set the date to the day the money left the account.',
  'Sett datoen til dagen pengene kom inn på kontoen.':
    'Set the date to the day the money arrived in the account.',
  'Skjul info': 'Hide info',
  'Vis info': 'Show info',
  'Skriv beløpet i kroner, for eksempel 1 250,00.':
    'Enter the amount in NOK, for example 1,250.00.',
  'Skriv det med komma eller punktum foran ørene, som 1 250,50.':
    'Use a comma or dot before the decimals, such as 1,250.50.',
  'Skriv svaret ditt': 'Write your answer',
  'Skriver …': 'Typing …',
  Varekjøp: 'Purchase of goods',
  'Velg penger inn eller ut først': 'Choose money in or money out first',
  'Velg type': 'Select type',
  'Velg «ingen valgt» og før den, eller prøv igjen.':
    'Select "none selected" and record it, or try again.',
  'Vi fikk ikke ført betalingen.': 'Could not record the payment.',
  'Vi fikk ikke hentet mva-meldingen.': 'Could not load the VAT return.',
  'Vi fikk ikke hentet registeret.': 'Could not load the register.',
  'Vi fikk ikke lagret dokumentet.': 'Could not save the document.',
  'Vi fikk ikke lagret endringen. Den opprinnelige føringen står som før.':
    'Could not save the change. The original entry remains unchanged.',
  'Vi fikk ikke lest bilaget. Fyll ut skjemaet selv.':
    'Could not read the receipt. Fill in the form manually.',
  'Vi fikk ikke oppdatert forslaget. Sjekk feltene selv.':
    'Could not update the suggestion. Check the fields manually.',
  'Den opprinnelige føringen blir stående og en motsatt føring legges ved siden av,':
    'The original entry remains and an offsetting entry is posted alongside it,',
  'slik bokføringsloven krever. Skal betalingen bli stående, men med andre opplysninger,':
    'as required by the Norwegian Bookkeeping Act. If the payment should remain with different details,',
  'bruk «Rediger» i stedet.': 'use "Edit" instead.',
  'føringen motpostert og den rettede lagt inn, slik bokføringsloven krever.':
    'the original entry is reversed and the corrected one posted, as required by the Norwegian Bookkeeping Act.',
  føring: 'entry',
  føringer: 'entries',
  'ikke lest': 'not read',
  'inn på': 'into',
  'ut fra': 'out of',
  'kontoen. Sjekk at det stemmer med det banken viser.':
    'the account. Check that this matches your bank statement.',

  // =========================================================================
  // /kontoplan/ — Chart of accounts (NS 4102)
  // =========================================================================
  'Administrer kontoer (NS 4102), kobling til næringsspesifikasjonen (SAF-T) og bankkontomerking.':
    'Manage accounts (NS 4102), mapping to the tax business specification (SAF-T), and bank account flags.',
  'Slik fungerer kontoplanen': 'How the chart of accounts works',
  'Hver konto havner i en post i næringsspesifikasjonen for det valgte året, og den samme posten brukes i SAF-T-filen. Kontonummeret kan ikke endres, og en konto det er ført på kan bare deaktiveres slik at historiske år forblir intakte.':
    'Each account maps to a line in the tax business specification for the selected year, and the same mapping is used in the SAF-T file. Account numbers cannot be changed, and an account with postings can only be disabled so historical years remain intact.',
  'Står selskapets penger på en annen konto enn 1920 (for eksempel driftskreditt på 2390 fra et annet program), merker du den som bankkonto så oversikten tar den med. Vil du også følge resultatet per avdeling, prosjekt eller driftsgren, setter du det opp under':
    'If the company holds funds in an account other than 1920 (for example, an overdraft facility on 2390 from another program), mark it as a bank account so the overview includes it. If you also want to track profit and loss by department, project, or branch, set that up under',
  'Henter kontoplanen …': 'Loading chart of accounts …',
  'Fire siffer, NS 4102.': 'Four digits, NS 4102.',
  'Post i næringsspesifikasjonen': 'Business specification line',
  'Foreslås ut fra kontonummeret når du har skrevet fire siffer.':
    'Suggested from the account number once you enter four digits.',
  'Regnskapsåret er avsluttet. Næringsspesifikasjonen for det er levert med disse postene, så de endres ikke her. En post som var feil, rettes ved å åpne året igjen først.':
    'This financial year is closed. Its business specification was filed with these mappings, so they cannot be changed here. To correct a line, reopen the year first.',
  'Med landbruk får selskapet kontoene fra landbrukets standard kontoplan (NIBIO), egne typer i registeret for melkeoppgjør, slakteoppgjør, produksjonstilskudd, kraftfôr og trekk, med riktig mva, og KI-en vet at et oppgjør fra Tine eller Nortura er et salg. Selskaper uten landbruk ser ingenting av dette.':
    'With agriculture enabled, the company gets accounts from the standard agricultural chart of accounts (NIBIO), dedicated payment types for milk settlements, slaughter settlements, production grants, concentrate feed, and deductions with the right VAT, and AI recognises settlements from Tine or Nortura as sales. Companies without agriculture see none of this.',
  'Ved årsslutt:': 'At year-end:',
  '(telling av dyr, fôr og korn) og': '(counting animals, feed, and grain) and',
  '(melk, poteter, kjøtt og ved til husholdningen).':
    '(milk, potatoes, meat, and firewood for the household).',
  'Slå på landbruk': 'Enable agriculture',
  'Slå av landbruk': 'Disable agriculture',
  'La næringskoden avgjøre': 'Let industry code decide',

  // /kontoplan/ dynamic JS strings
  'Aktiv, bankkonto': 'Active, bank account',
  'Av. Selskapet er ikke registrert med næringskode for jordbruk (01) eller skogbruk (02).':
    'Off. The company is not registered with an NACE industry code for agriculture (01) or forestry (02).',
  'Deaktivert. Kontoen tilbys ikke i nye føringer.':
    'Disabled. The account is not offered in new entries.',
  'Et forslag, ikke en avgjørelse: velg en annen post hvis den passer bedre.':
    'A suggestion, not final: choose another line if it fits better.',
  'Ingen post for året': 'No line for this year',
  'Ingen post (NA)': 'No line (NA)',
  'Kontoene står der fortsatt; deaktiver dem i listen hvis de er i veien.':
    'The accounts remain in place; disable them in the list if they are in the way.',
  'Landbruk er slått av.': 'Agriculture has been disabled.',
  'Landbruk er slått på.': 'Agriculture has been enabled.',
  'Slått av.': 'Turned off.',
  'Slått på.': 'Turned on.',
  'Valgt for hånd': 'Manually selected',
  'Vi fikk ikke hentet om landbruk er slått på.':
    'Could not check whether agriculture is enabled.',
  'Vi fikk ikke endret landbruk.': 'Could not update agriculture setting.',
  'Vi fikk ikke hentet kontoplanen.': 'Could not load the chart of accounts.',
  'Brukes av Myntos': 'Used by Myntos',
  'Endre post': 'Change mapping',
  'Ikke bankkonto': 'Not a bank account',
  'Ikke lenger bankkonto. Oversikten regner ikke kontoen med i banken.':
    'No longer a bank account. The overview will exclude this account from bank balances.',
  'Kontoen ble ikke lagt til.': 'Could not add the account.',
  'Kontoen er lagt til.': 'Account added.',
  'Kontoen må ha et navn.': 'The account must have a name.',
  'Kontonummeret må være fire siffer, som i NS 4102.':
    'The account number must be four digits, as in NS 4102.',
  'Legg til landbrukskontoene': 'Add agriculture accounts',
  'Merk som bankkonto': 'Mark as bank account',
  'Merket som bankkonto. Oversikten regner kontoen med i banken.':
    'Marked as a bank account. The overview will include this account in bank balances.',
  Kontoene: 'The accounts',
  'fantes fra før med et annet navn og er ikke endret. Landbrukstypene som bruker':
    'already existed with a different name and were not changed. The agriculture types using',
  'de numrene': 'those numbers',
  'det nummeret': 'that number',

  // =========================================================================
  // /manuelt-bilag/ — Manual journal entries
  // =========================================================================
  'Før frie debet- og kreditposteringer uten banklinje, for eksempel ved årsslutt og omposteringer. Vanlige betalinger føres i':
    'Post free-form debit and credit entries without a bank line, for example at year-end or for reclassifications. Regular payments are recorded under',
  'Når bruker jeg manuelt bilag?': 'When should I use a manual journal entry?',
  'Bruk manuelt bilag for endring i varelager og buskap, kostnader som hører til et annet år, avskrivninger og flytting av en saldo fra en konto til en annen.':
    'Use manual journal entries for changes in inventory and livestock, expenses belonging to another year, depreciation, and transferring a balance from one account to another.',
  'Henter manuelle bilag …': 'Loading manual journal entries …',
  'Nytt manuelt bilag': 'New manual journal entry',
  'Årsoppgjørsføringer dateres 31. desember.': 'Year-end entries are dated 31 December.',
  Bilagstekst: 'Voucher description',
  'Endring varelager': 'Change in inventory',
  'Hvorfor bilaget føres, og for et anslag hvordan beløpet er regnet ut. Den lagres sammen med bilaget og kan ikke endres etterpå.':
    'Why the voucher is being posted, and for estimates how the amount was calculated. Saved with the voucher and cannot be changed afterwards.',
  'Med mva-kode er beløpet inkludert mva, og Myntos lager mva-linjen på 2700 eller 2710 selv. Kunder og leverandører velges på linjer på 1500 og 2400.':
    'When a VAT code is selected, the amount is incl. VAT and Myntos creates the VAT line on 2700 or 2710 automatically. Customers and suppliers are chosen on lines for 1500 and 2400.',
  'Valgfritt: telleliste, avskrivningsplan, kontoutskrift eller utregningen bak beløpet. Lastes opp når bilaget er ført.':
    'Optional: stocktake list, depreciation schedule, statement, or supporting calculation. Uploaded once the voucher is posted.',
  'Avbryt rettingen': 'Cancel correction',
  'Før bilaget': 'Post voucher',
  'Førte manuelle bilag': 'Posted manual journal entries',

  // /manuelt-bilag/ dynamic JS strings
  'Bilaget blir stående, og et speilvendt bilag føres i samme periode. Er bare beløpet eller kontoen feil, bruk «Rett» i stedet.':
    'The voucher remains in the ledger, and a mirrored reversal voucher is posted in the same period. If only the amount or account is wrong, use "Correct" instead.',
  'Du kan se de manuelle bilagene, men rollen din kan ikke føre dem.':
    'You can view manual journal entries, but your role cannot post them.',
  'Fylt ut fra beskrivelsen din. Kontroller linjene og trykk «Kontroller» før du fører.':
    'Filled in from your description. Review the lines and click "Validate" before posting.',
  'Før rettingen': 'Post correction',
  'Fører bilaget …': 'Posting voucher …',
  'Fører rettingen …': 'Posting correction …',
  'Vi fikk ikke ført bilaget.': 'Could not post the voucher.',
  'Vi fikk ikke kontrollert bilaget.': 'Could not validate the voucher.',
  'Vi fikk ikke lastet opp dokumentene.': 'Could not upload the documents.',
  'Vi fikk ikke reversert bilaget.': 'Could not reverse the voucher.',
  'Begrunnelse for reverseringen': 'Reason for reversal',
  'Legg ved dokumenter': 'Attach documents',
  'Reverser bilaget': 'Reverse voucher',
  'Velg en dato.': 'Choose a date.',
  'et bilag i et annet år': 'a voucher in another year',
  Rett: 'Correct',
  Reversering: 'Reversal',

  // =========================================================================
  // /perioder/ — Period lock & audit event log
  // =========================================================================
  'Kontroll og sporing': 'Control & audit trail',
  Periodelås: 'Period lock',
  Hendelseslogg: 'Event log',
  'Lås avsluttede måneder mot utilsiktede føringer, og gjennomgå eller eksporter selskapets hendelseslogg.':
    'Lock completed months against accidental postings, and review or export the company event log.',
  'Henter periodelås og hendelseslogg …': 'Loading period lock and event log …',
  'Periodelås per måned': 'Period lock by month',
  'En låst måned stanser nye bilag og reverseringer med dato i måneden. Opplåsing krever alltid en skriftlig begrunnelse som lagres i loggen.':
    'A locked month blocks new vouchers and reversals dated within that month. Unlocking always requires a written reason stored in the audit log.',
  'Dette regnskapsåret er avsluttet under': 'This financial year is closed under',
  '. Ingen måneder kan endres mens året er avsluttet.':
    '. No months can be changed while the year is closed.',
  'Du har lesetilgang her. Bare eier eller administrator kan låse eller låse opp måneder.':
    'You have read-only access here. Only an owner or administrator can lock or unlock months.',
  'Lås til og med måned': 'Lock through month',
  'Praktisk etter levert mva-termin eller ferdig bankavstemming. Allerede låste måneder forblir urørt.':
    'Handy after filing a VAT period or completing bank reconciliation. Already locked months remain untouched.',
  'Til og med måned': 'Through month',
  'Januar (01)': 'January (01)',
  'Februar (02)': 'February (02)',
  'Mars (03)': 'March (03)',
  'April (04)': 'April (04)',
  'Mai (05)': 'May (05)',
  'Juni (06)': 'June (06)',
  'Juli (07)': 'July (07)',
  'August (08)': 'August (08)',
  'September (09)': 'September (09)',
  'Oktober (10)': 'October (10)',
  'November (11)': 'November (11)',
  'Desember (12)': 'December (12)',
  'F.eks. Låst etter 1. mva-termin': 'E.g. Locked after VAT period 1',
  'Lås til og med valgt måned': 'Lock through selected month',
  'Låse- og opplåsingshistorikk (': 'Lock and unlock history (',
  'Utført av': 'Performed by',
  'Begrunnelse / notat': 'Reason / note',
  'Ingen låsinger eller opplåsinger registrert for dette regnskapsåret ennå.':
    'No locks or unlocks recorded for this financial year yet.',
  'Samlet revisjonsspor for selskapet: førte bilag og reverseringer, periodelås, årsavslutning, innsendinger og tilgang.':
    'Complete audit trail for the company: posted vouchers and reversals, period locks, year-end closing, submissions, and access changes.',
  Innsending: 'Submission',
  'Handling og detaljer': 'Action and details',
  'Ingen hendelser matcher filteret.': 'No events match your filter.',
  Forrige: 'Previous',

  // /perioder/ dynamic JS strings
  '0 hendelser': '0 events',
  'Begrunnelse for opplåsing (påkrevd)': 'Reason for unlocking (required)',
  'Bekreft opplåsing': 'Confirm unlock',
  'Hvorfor må denne måneden åpnes igjen?': 'Why does this month need to be reopened?',
  'Kunne ikke låse opp perioden.': 'Could not unlock the period.',
  'Kunne ikke låse perioden.': 'Could not lock the period.',
  'Kunne ikke låse periodene.': 'Could not lock the periods.',
  'Lås måned': 'Lock month',
  'Lås opp': 'Unlock',
  'Låst opp': 'Unlocked',
  'Skriv en begrunnelse før du låser opp perioden.':
    'Enter a reason before unlocking the period.',
  'Vi fikk ikke hentet hendelsesloggen.': 'Could not load the event log.',
  'Vi fikk ikke hentet periodelås og hendelseslogg.':
    'Could not load period lock and event log.',
  'Vi fikk ikke hentet valgt regnskapsår.': 'Could not load the selected financial year.',

  // =========================================================================
  // /periodisering/ — Accruals & deferrals
  // =========================================================================
  'Fordel forskuddsbetalte kostnader og inntekter jevnt over månedene de gjelder for, som balanserte bilag i':
    'Spread prepaid expenses and deferred revenue evenly across the months they apply to, as balanced vouchers in',
  'Merverdiavgift (mva):': 'Value-added tax (VAT):',
  'Etter merverdiavgiftsloven blir hele mva-beløpet stående i terminen til det opprinnelige kjøps- eller salgsbilaget. Oppgi alltid':
    'Under the Norwegian VAT Act, the entire VAT amount remains in the period of the original purchase or sales voucher. Always enter',
  'nettobeløpet uten mva': 'the net amount excl. VAT',
  'når du oppretter en periodiseringsplan.': 'when creating an accrual schedule.',
  'Henter periodiseringer …': 'Loading accruals …',
  'Ny periodiseringsplan': 'New accrual schedule',
  'Du har lesetilgang til dette regnskapet. Det er medlemmer med skrivetilgang som oppretter og bokfører periodiseringer.':
    'You have read-only access to these books. Members with write access can create and post accruals.',
  'Forskuddsbetalt kostnad': 'Prepaid expense',
  'Forskuddsfakturert inntekt': 'Deferred revenue',
  'For eksempel Årsforsikring 2026 eller Husleie Q1':
    'For example Annual insurance 2026 or Rent Q1',
  'Nettobeløp (eks. mva)': 'Net amount (excl. VAT)',
  'Eventuell avrundingsdifferanse på øre legges på siste termin.':
    'Any rounding difference in øre is placed on the final instalment.',
  Balansekonto: 'Balance sheet account',
  'Standardkonto opprettes automatisk hvis den mangler i kontoplanen.':
    'The default account is created automatically if missing from your chart of accounts.',
  Startmåned: 'Start month',
  'Antall måneder (2 til 60)': 'Number of months (2 to 60)',
  'Omklassifiseringsdato (valgfri)': 'Reclassification date (optional)',
  'Tomt felt bruker datoen på kildebilaget, eller den 1. i startmåneden.':
    'Leave blank to use the source voucher date, or the 1st of the start month.',
  'Før omklassifiseringsbilag (flytt beløpet fra resultatkontoen til balansekontoen først)':
    'Post reclassification voucher (move the amount from the P&L account to the balance sheet account first)',
  'Bokfør forfalte terminer med en gang (til og med i dag)':
    'Post due instalments immediately (up to and including today)',
  'Valgfrie koblinger og notat': 'Optional links and note',
  'Motpart (kunde eller leverandør)': 'Counterparty (customer or supplier)',
  'Kildebilag-ID (valgfritt)': 'Source voucher ID (optional)',
  'Intern bilags-ID': 'Internal voucher ID',
  'Kobler planen til opprinnelig kjøps- eller salgsbilag.':
    'Links the schedule to the original purchase or sales voucher.',
  'Dimensjoner (avdeling, prosjekt, driftsgren)':
    'Dimensions (department, project, branch)',
  'Notat / begrunnelse': 'Note / justification',
  'Forhåndsvis plan': 'Preview schedule',
  'Opprett periodiseringsplan': 'Create accrual schedule',
  Bokføringsdato: 'Posting date',
  Periodiseringsplaner: 'Accrual schedules',
  Fullførte: 'Completed',
  Avbrutte: 'Cancelled',
  Reverserte: 'Reversed',
  'Ingen periodiseringsplaner funnet.': 'No accrual schedules found.',

  // /periodisering/ dynamic JS strings
  'Antall måneder må være mellom 2 og 60.': 'Number of months must be between 2 and 60.',
  'Avbryt gjenværende': 'Cancel remaining',
  'Begrunnelse for tilbakeføring (minst 10 tegn, bokføringsforskriften § 5-12)':
    'Reason for reversal (at least 10 characters, Norwegian Bookkeeping Regulation § 5-12)',
  'Begrunnelsen må være minst 10 tegn.': 'The reason must be at least 10 characters.',
  'Bekreft avbrytelse': 'Confirm cancellation',
  'Bekreft tilbakeføring': 'Confirm reversal',
  Gjenstår: 'Remaining',
  'Kildebilag-ID må være et positivt heltall.': 'Source voucher ID must be a positive integer.',
  'Kunne ikke avbryte planen.': 'Could not cancel the schedule.',
  'Kunne ikke bokføre forfalte terminer.': 'Could not post due instalments.',
  'Kunne ikke bokføre terminen.': 'Could not post the instalment.',
  'Kunne ikke forhåndsvise planen.': 'Could not preview the schedule.',
  'Kunne ikke hente periodiseringsplaner.': 'Could not load accrual schedules.',
  'Kunne ikke opprette periodiseringsplanen.': 'Could not create the accrual schedule.',
  'Kunne ikke tilbakeføre bilagene.': 'Could not reverse the vouchers.',
  'Oppgi et gyldig nettobeløp større enn null (for eksempel 12 000,00).':
    'Enter a valid net amount greater than zero (for example 12,000.00).',
  'Opprett et selskap før du bruker periodisering.':
    'Create a company before using accruals.',
  'Skriv en beskrivelse for periodiseringen.': 'Enter a description for the accrual schedule.',
  'Skriv hvorfor bilagene tilbakeføres': 'Describe why the vouchers are being reversed',
  Tilbakefør: 'Reverse',
  'Tilbakefør termin': 'Reverse instalment',
  'Totalt nettobeløp': 'Total net amount',
  'Velg en resultatkonto.': 'Select an income statement account.',
  'Velg startmåned (ÅÅÅÅ-MM).': 'Choose a start month (YYYY-MM).',
  'Årsak til at gjenværende terminer avbrytes (valgfri)':
    'Reason for cancelling remaining instalments (optional)',
  'For eksempel Oppsagt avtale': 'For example Terminated contract',
  'Resultatkonto / balansekonto': 'P&L account / balance sheet account',
  Inntektskonto: 'Revenue account',
  Omklassifiseringsbilag: 'Reclassification voucher',

  // =========================================================================
  // /regnskap/ — Financial reports & statutory specifications
  // =========================================================================
  'Regnskap | Myntos': 'Accounting & reports | Myntos',
  'Regnskap og lovpålagte rapporter': 'Accounting & statutory reports',
  'Resultatregnskap og balanse, saldobalanse, hovedbok, kunde- og leverandørspesifikasjon og mva-spesifikasjon (bokføringsloven § 5). Hver rapport kan lastes ned som PDF eller CSV for Excel.':
    'Income statement and balance sheet, trial balance, general ledger, customer and supplier sub-ledger, and VAT specification (Norwegian Bookkeeping Act § 5). Every report can be downloaded as PDF or CSV for Excel.',
  'Henter regnskapet …': 'Loading financial reports …',
  Regnskapsrapporter: 'Accounting reports',
  'Resultat og balanse': 'Income statement & balance sheet',
  'Kunde- og leverandørspesifikasjon': 'Customer & supplier ledger',
  'MVA-spesifikasjon': 'VAT specification',
  'Visningsmåte for resultat og balanse': 'Display mode for income statement and balance sheet',
  'År for år': 'Year by year',
  'Valgt periode': 'Selected period',
  'Trykk på en linje for å se kontoene bak, og på et beløp for å se bilagene.':
    'Click any line to inspect the underlying accounts, and any amount to view the vouchers.',
  'Slik den står ved utgangen av hvert år, eller i dag for året som pågår.':
    'As it stands at the end of each year, or today for the current year.',
  'Tallene er lest av det som er ført, uten mva, og er ikke et innsendt årsregnskap eller en skattemelding. Før et år er avsluttet har det ingen skattekostnad, med mindre det gamle programmet førte en, og resultatet står som «Udisponert resultat» under egenkapitalen. Årene avsluttes under':
    'These figures are read directly from posted entries, excl. VAT, and are not a submitted annual report or tax return. Before a year is closed it has no tax expense unless imported from a previous program, and net profit/loss appears as "Unallocated profit/loss" under equity. Years are closed under',
  ', og for et aksjeselskap leveres årsregnskapet til Regnskapsregisteret under':
    ', and for a limited company (AS) the annual accounts are filed with Regnskapsregisteret under',
  '. Hvert bilag ser du under': '. Individual vouchers can be viewed under',
  'Ingenting er ført ennå': 'Nothing posted yet',
  'Når det er ført bilag, står resultatet og balansen for hvert år her. Kommer du fra et annet program, kan du':
    'Once vouchers have been posted, the income statement and balance sheet for each year will appear here. If you are moving from another program, you can',
  'hente regnskapet derfra': 'import your books from there',
  ', også for tidligere år.': ', including previous years.',
  'Vis kontoer uten bevegelse': 'Show accounts with no activity',
  Kontonavn: 'Account name',
  'Ingen saldoer eller bevegelser i valgt periode.':
    'No balances or movements in the selected period.',
  'Alle, eller f.eks. 1920': 'All, or e.g. 1920',
  'Ingen kontobevegelser i valgt periode.': 'No account movements in the selected period.',
  'Kunder (1500)': 'Customers (1500)',
  'Leverandører (2400)': 'Suppliers (2400)',
  'Vis parter med null i saldo': 'Show parties with zero balance',
  'Ikke forfalt': 'Not due',
  '1-30 d': '1–30 days',
  '31-60 d': '31–60 days',
  '61-90 d': '61–90 days',
  'Over 90 d': 'Over 90 days',
  'Ingen parter med åpne poster eller bevegelser.':
    'No parties with open items or movements.',
  'Sammendrag per SAF-T mva-kode': 'Summary by SAF-T VAT code',
  'Ingen mva-kodede posteringer i valgt periode.':
    'No VAT-coded postings in the selected period.',
  'Underliggende bilagslinjer': 'Underlying voucher lines',
  'Sortert etter posteringsdato. Tallene er bokført mva i øre; selve mva-meldingen under':
    'Sorted by posting date. Figures show posted VAT in øre; the VAT return under',
  'runder hver kode til hele kroner ved innsending.':
    'rounds each code to whole kroner upon submission.',
  Postert: 'Posted',
  'Utg. mva': 'Out. VAT',
  'Inng. mva': 'In. VAT',

  // /regnskap/ dynamic JS strings
  'Du har ikke tilgang til å lese regnskapet for dette selskapet.':
    'You do not have permission to view the ledger for this company.',
  'Avstemt mot hovedbok': 'Reconciled with general ledger',
  'Avvik funnet': 'Discrepancy found',
  'Debet og kredit stemmer': 'Debits and credits balance',
  'Netto mva til gode': 'Net VAT refundable',
  'Netto mva å betale': 'Net VAT payable',
  'Sum debet': 'Total debit',
  'Sum kredit': 'Total credit',
  'Sum periode debet': 'Period debit total',
  'Sum periode kredit': 'Period credit total',
  'Sum inngående mva (fradrag)': 'Total input VAT (deductible)',
  'Sum ubetalt leverandører': 'Total unpaid suppliers',
  'Sum utestående kunder': 'Total outstanding customers',
  'Sum utgående mva': 'Total output VAT',
  'Tidligere regnskapsår er ikke avsluttet under Årsavslutning. Udisponert resultat fra tidligere år vises på egen linje nederst slik at IB og UB balanserer.':
    'Prior financial years have not been closed under Year-end closing. Unallocated profit/loss from prior years is shown on a separate line at the bottom so opening and closing balances reconcile.',
  'Tidligere regnskapsår er ikke avsluttet under Årsavslutning.':
    'Prior financial years have not been closed under Year-end closing.',
  'Udisponert resultat fra tidligere år vises på egen linje nederst slik at IB og UB balanserer.':
    'Unallocated profit/loss from prior years is shown on a separate line at the bottom so opening and closing balances reconcile.',
  'Utgående saldo og periodesum': 'Closing balance and period total',
  'Vi fikk ikke hentet hovedboken.': 'Could not load the general ledger.',
  'Vi fikk ikke hentet kunde- og leverandørspesifikasjonen.':
    'Could not load the customer and supplier ledger.',
  'Vi fikk ikke hentet mva-spesifikasjonen.': 'Could not load the VAT specification.',
  'Vi fikk ikke hentet perioderapporten.': 'Could not load the period report.',
  'Vi fikk ikke hentet regnskapet.': 'Could not load the financial reports.',
  'Vi fikk ikke hentet saldobalansen.': 'Could not load the trial balance.',
  Eiendel: 'Asset',
  'Inngående mva (fradrag)': 'Input VAT (deductible)',
  'Ikke rapporterbar': 'Not reportable',
  'ingen bilag': 'no vouchers',
  avsluttet: 'closed',
  'ikke avsluttet': 'not closed',
  Balansekontroll: 'Balance check',

  // =========================================================================
  // /tidligere-program/ — Import from another accounting program
  // =========================================================================
  'Hent regnskapet fra et annet program | Myntos':
    'Import your books from another program | Myntos',
  'Slipp eksportfilene fra ditt forrige regnskapsprogram her: SAF-T, Tripletex Årsregnskap (ZIP/CSV), SIE4, GBAT10, Excel/CSV eller bilagsarkiv. Myntos gjenkjenner formatet automatisk og viser alt før noe føres.':
    'Drop export files from your previous accounting program here: SAF-T, Tripletex Annual Accounts (ZIP/CSV), SIE4, GBAT10, Excel/CSV, or a voucher archive. Myntos detects the format automatically and shows everything before anything is posted.',
  'Programmet du kommer fra': 'Program you are moving from',
  'Velg program': 'Select program',
  '24SevenOffice / Finago': '24SevenOffice / Finago',
  'Agro Økonomi / Matrix / Centiga': 'Agro Økonomi / Matrix / Centiga',
  'DNB Regnskap': 'DNB Regnskap',
  Duett: 'Duett',
  'Fortnox / Bokio (SIE4)': 'Fortnox / Bokio (SIE4)',
  'Luca Regnskap': 'Luca Regnskap',
  QuickBooks: 'QuickBooks',
  'SpareBank 1 Regnskap': 'SpareBank 1 Regnskap',
  Systima: 'Systima',
  'Uni Economy (Unimicro)': 'Uni Economy (Unimicro)',
  'Visma Business / Global / .net / Mamut': 'Visma Business / Global / .net / Mamut',
  'Visma eAccounting (Spiris)': 'Visma eAccounting (Spiris)',
  Xero: 'Xero',
  Xledger: 'Xledger',
  'Et annet program': 'Another program',
  'Hvor langt innlesingen har kommet': 'Import progress',
  'Se over': 'Review',
  Ført: 'Posted',
  'Henter innlesing …': 'Loading import …',
  'Last opp regnskapsfilene': 'Upload accounting files',
  'Slipp eksportfiler fra det gamle programmet her':
    'Drop export files from your previous program here',
  'Dra filene hit, eller trykk for å velge. SAF-T (XML/ZIP), Tripletex Årsregnskap (ZIP/CSV), SIE4 (.se/.si), GBAT10, hovedbok/saldobalanse/lister (CSV/Excel) eller bilagsarkiv (ZIP/PDF).':
    'Drag files here, or click to select. SAF-T (XML/ZIP), Tripletex Annual Accounts (ZIP/CSV), SIE4 (.se/.si), GBAT10, general ledger/trial balance/lists (CSV/Excel), or voucher archive (ZIP/PDF).',
  'Gjenkjenner filformat og program …': 'Detecting file format and program …',
  'Flere valg': 'More options',
  Eksportformat: 'Export format',
  'Automatisk gjenkjenning (anbefalt)': 'Automatic detection (recommended)',
  'SAF-T Financial (XML / ZIP)': 'SAF-T Financial (XML / ZIP)',
  'Tripletex Årsregnskap (CSV / ZIP)': 'Tripletex Annual Accounts (CSV / ZIP)',
  'Nordisk SIE4 (.se / .si)': 'Nordic SIE4 (.se / .si)',
  'Norsk GBAT10': 'Norwegian GBAT10',
  'Hovedbok / bilagsjournal (CSV)': 'General ledger / voucher journal (CSV)',
  'Hovedbok / bilagsjournal (Excel .xlsx)': 'General ledger / voucher journal (Excel .xlsx)',
  'Myntos oppdager formatet automatisk. Overstyr bare dersom du vil tvinge et bestemt format.':
    'Myntos detects the format automatically. Only override if you want to force a specific format.',
  'Til og med (valgfritt)': 'Through date (optional)',
  'Tomt for alt i filene. Har du allerede ført bilag i Myntos i år, velg dagen før det første av dem.':
    'Leave blank to import everything in the files. If you have already posted vouchers in Myntos this year, choose the day before the first one.',
  'Last opp og les filene': 'Upload and read files',
  'Støttede programmer og eksportformater (18 regnskapsprogrammer)':
    'Supported programs and export formats (18 accounting programs)',
  'SAF-T (XML/ZIP), SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), SIE4, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (XML/ZIP), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), GBAT10, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (ZIP), hovedbok/saldobalanse (CSV/Excel), kontakt-/produktlister og bilagsarkiv (ZIP).':
    'SAF-T (ZIP), general ledger/trial balance (CSV/Excel), contact/product lists, and voucher archive (ZIP).',
  'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML from Import Centre), general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML), GBAT10, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'Komplett eksport (ZIP med SAF-T og vedlegg), SAF-T per år, Excel-eksport og bilags-ZIP.':
    'Complete export (ZIP with SAF-T and attachments), annual SAF-T, Excel export, and voucher ZIP.',
  'Nordisk SIE4 (.se/.si), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'Nordic SIE4 (.se/.si), general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), Excel-eksport (hovedbok/saldobalanse), lister og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML), Excel export (general ledger/trial balance), lists, and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), hovedbok/saldobalanse (Excel/CSV), kontakt-/produktlister og bilags-ZIP.':
    'SAF-T (ZIP/XML), general ledger/trial balance (Excel/CSV), contact/product lists, and voucher ZIP.',
  'General Ledger og Trial Balance (CSV/Excel), kunde-/leverandør- og produktlister.':
    'General Ledger and Trial Balance (CSV/Excel), customer/supplier and product lists.',
  'SAF-T (ZIP/XML), Årsregnskap CSV-eksport (ZIP eller løse CSV-er), bilagsutskrift (PDF), GBAT10 og lister.':
    'SAF-T (ZIP/XML), Annual Accounts CSV export (ZIP or individual CSVs), voucher printout (PDF), GBAT10, and lists.',
  'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (Excel/CSV) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML from Import Centre), general ledger/trial balance (Excel/CSV), and voucher archive (ZIP).',
  'SAF-T (XML/ZIP), GBAT10, SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), GBAT10, SIE4, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'Komplett firmaeksport (ZIP med SAF-T og vedlegg), SAF-T per år, SIE4 (.se) og Excel/CSV.':
    'Complete company export (ZIP with SAF-T and attachments), annual SAF-T, SIE4 (.se), and Excel/CSV.',
  'Account Transactions og Trial Balance (CSV/Excel), kontakter (Contacts) og produkter (Items).':
    'Account Transactions and Trial Balance (CSV/Excel), Contacts, and Items.',
  'SAF-T (XML/ZIP), hovedbok/saldobalanse (Excel/CSV), lister og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), general ledger/trial balance (Excel/CSV), lists, and voucher archive (ZIP).',
  'Ingenting føres før du har sett over det. Filene ligger hos Myntos bare til regnskapet er ført eller innlesingen er forkastet, og høyst i 14 dager. Ta vare på dem selv: sammen med det gamle programmets bilagsarkiv er de dokumentasjonen for årene før Myntos.':
    'Nothing is posted until you have reviewed it. Files are stored in Myntos only until the books are posted or the import is discarded, and for at most 14 days. Keep your own copy: together with the old program\'s voucher archive, they form your statutory documentation for the years before Myntos.',
  'Gjenkjente tilleggsfiler': 'Recognised supplementary files',
  'Disse filene ble automatisk gjenkjent som bilagsarkiv, saldobalanse eller registre. Forhåndsvis først og importer det du ønsker.':
    'These files were automatically recognised as a voucher archive, trial balance, or registers. Preview first and import what you want.',
  'Dokumenter fra eksporten': 'Documents from the export',
  'Kvitteringene, fakturaene og de andre filene i eksporten fra det gamle programmet, med mappen de lå i. De ligger ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert dokument hører til, men de er tatt vare på i Myntos sammen med regnskapet.':
    'Receipts, invoices, and other files from the old program\'s export, keeping their original folder structure. They are not attached to individual vouchers because the export does not specify which voucher each file belongs to, but they are archived in Myntos alongside your books.',
  'Søk i mapper og filnavn': 'Search folders and filenames',
  'Vedlegg fra Tripletex': 'Attachments from Tripletex',
  'SAF-T-filene har ikke kvitteringene og fakturaene bak bilagene. Tripletex skriver dem ut samlet: under Bilag → Bilagsoversikt velger du perioden, huker av i kolonnen «Dato», velger «Skriv ut valgte bilag» og laster ned PDF-en. Myntos deler den opp og legger hvert bilags sider på bilaget med samme nummer, når bilagene er hentet over.':
    'SAF-T files do not include the receipts and invoices behind vouchers. Tripletex exports them together: under Vouchers → Voucher overview, select the period, tick the "Date" column, choose "Print selected vouchers", and download the PDF. Myntos splits it and attaches each voucher\'s pages to the matching voucher number once the books have been imported.',
  'Utskrift av bilag med vedlegg': 'Voucher printout with attachments',
  'Dra PDF-ene hit, eller trykk for å velge. Gjerne en for hver måned.':
    'Drag PDFs here, or click to select. Ideally one for each month.',
  'Last opp og les utskriftene': 'Upload and read printouts',
  'Sammenlign med det gamle programmet': 'Compare with the previous program',
  'Fører du i begge programmene en periode, tar du ut en ny eksportfil (SAF-T, Tripletex CSV, SIE4 eller hovedbok) for året fra det gamle og laster den opp her. Myntos sammenligner det som er ført fra 1. januar per konto, per kunde og leverandør, og mva per termin.':
    'If you run both programs in parallel for a period, export a fresh file (SAF-T, Tripletex CSV, SIE4, or general ledger) for the year from the old program and upload it here. Myntos compares everything posted from 1 January by account, by customer and supplier, and VAT by period.',
  'Ny eksportfil fra det gamle programmet (SAF-T, Tripletex CSV, SIE4 eller hovedbok)':
    'New export file from the previous program (SAF-T, Tripletex CSV, SIE4, or general ledger)',
  'Tomt for til og med det siste bilaget i filen.':
    'Leave blank to compare through the last voucher in the file.',
  'Last opp og sammenlign': 'Upload and compare',
  'Tidligere innlesinger': 'Previous imports',

  // /tidligere-program/ dynamic JS strings (both full concatenated sentences and sub-segments)
  'Alt føres samlet, og bilagene kan ikke endres etterpå. Rettelser gjøres i det gamle programmet.':
    'Everything is posted together, and vouchers cannot be modified afterwards. Make corrections in the old program.',
  'Alt føres samlet, og bilagene kan ikke endres etterpå. Rettelser gjøres i det gamle':
    'Everything is posted together, and vouchers cannot be modified afterwards. Make corrections in the old',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden eller gjøre noe annet imens: når du kommer tilbake, står resultatet her.':
    'Processing happens on Myntos servers, not in your browser. You can close the page or do something else in the meantime: the result will be here when you return.',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden imens: når du kommer tilbake, står resultatet her.':
    'Processing happens on Myntos servers, not in your browser. You can close the page in the meantime: the result will be here when you return.',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden eller gjøre noe annet':
    'Processing happens on Myntos servers, not in your browser. You can close the page or do something else',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden imens: når du kommer':
    'Processing happens on Myntos servers, not in your browser. You can close the page in the meantime: when you come',
  'imens: når du kommer tilbake, står resultatet her.':
    'in the meantime: the result will be here when you return.',
  'tilbake, står resultatet her.': 'back, the result will be here.',
  'Balanserer. Åpne Inngående balanse for å kontrollere og føre.':
    'Balances. Open Opening balance to review and post.',
  'Bare en administrator eller eier kan legge til kontoer i kontoplanen og avdelinger, og dermed føre dette.':
    'Only an administrator or owner can add accounts to the chart of accounts and departments, and thereby post this import.',
  'Bilagene er hentet fra før, så bare dokumentene tas vare på. Det som tas vare på, kan ikke slettes: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'The vouchers have already been imported, so only the documents will be archived. Archived documents cannot be deleted: the Norwegian Bookkeeping Act requires documentation to be retained for five years after the financial year.',
  'Bilagene er hentet fra før, så bare dokumentene tas vare på. Det som tas vare på, kan':
    'The vouchers have already been imported, so only the documents will be archived. What is archived cannot',
  'Bilagene står i journalen «Bilag fra tidligere regnskapsprogram». De vises under Bilag, ikke under Betaling, og teller i saldoene, mva-meldingen og årsoppgjøret.':
    'The vouchers are stored in the "Vouchers from previous accounting program" journal. They appear under Vouchers, not under Payments, and are included in balances, VAT returns, and year-end closing.',
  'Bilagene står i journalen «Bilag fra tidligere regnskapsprogram». De vises under Bilag,':
    'The vouchers are stored in the "Vouchers from previous accounting program" journal. They appear under Vouchers,',
  'ikke under Betaling, og teller i saldoene, mva-meldingen og årsoppgjøret.':
    'not under Payments, and are included in balances, VAT returns, and year-end closing.',
  'Dette blir ført': 'What will be posted',
  'Dette legges i bilagsarkivet': 'What will be added to the voucher archive',
  'Dokumentene fra eksporten': 'Documents from the export',
  'Dokumentene i eksporten': 'Documents in the export',
  'Dokumentene legges ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert av dem hører til. De tas vare på med mappen de lå i, og du finner dem under «Dokumenter fra eksporten» på denne siden.':
    'The documents are not attached to individual vouchers because the export does not say which voucher each belongs to. They are archived with their original folders under "Documents from the export" on this page.',
  'Dokumentene legges ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert av dem':
    'The documents are not attached to individual vouchers because the export does not specify which voucher each',
  'hører til. De tas vare på med mappen de lå i, og du finner dem under «Dokumenter fra':
    'belongs to. They are archived with their original folders under "Documents from',
  'eksporten» på denne siden.': 'the export" on this page.',
  'Du finner dem under Bilag, der «Bare bilag med dokument» viser dem alene: trykk på et bilagsnummer for å se linjene og dokumentet. Har du flere måneder, laster du opp neste utskrift over.':
    'You can find them under Vouchers, where "Only vouchers with documents" filters to them: click a voucher number to view its lines and document. If you have more months, upload the next printout above.',
  'Du finner dem under Bilag, der «Bare bilag med dokument» viser dem alene: trykk på et':
    'You can find them under Vouchers, where "Only vouchers with documents" filters to them: click a',
  'bilagsnummer for å se linjene og dokumentet. Har du flere måneder, laster du opp neste':
    'voucher number to view its lines and document. If you have more months, upload the next',
  'utskrift over.': 'printout above.',
  'Filene er slettet etter 14 dager. Forkast og last dem opp på nytt.':
    'The files were deleted after 14 days. Discard and upload them again.',
  'Utskriftene er slettet etter 14 dager. Forkast og last dem opp på nytt.':
    'The printouts were deleted after 14 days. Discard and upload them again.',
  'Filen kunne ikke leses.': 'The file could not be read.',
  'Filene kunne ikke leses': 'Could not read the files',
  'Utskriftene kunne ikke leses': 'Could not read the printouts',
  'Forhåndsvis linjer': 'Preview lines',
  'Forhåndsviser …': 'Previewing …',
  'Grunnlag i Myntos': 'Basis in Myntos',
  'Grunnlag i filen': 'Basis in file',
  'Handlingen feilet.': 'Action failed.',
  'Hva som ble sammenlignet': 'What was compared',
  'Hvert bilag blir en PDF med Tripletex-siden først og vedleggene etter, slik Tripletex skrev dem ut. Det som legges i bilagsarkivet, kan ikke tas ut igjen: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'Each voucher becomes a PDF with the Tripletex cover page first followed by its attachments, as Tripletex printed them. Files placed in the voucher archive cannot be removed: the Norwegian Bookkeeping Act requires retention for five years after the financial year.',
  'Hvert bilag blir en PDF med Tripletex-siden først og vedleggene etter, slik Tripletex':
    'Each voucher becomes a PDF with the Tripletex cover page first followed by its attachments, as Tripletex',
  'skrev dem ut. Det som legges i bilagsarkivet, kan ikke tas ut igjen: bokføringsloven':
    'printed them. Files placed in the voucher archive cannot be removed: the Norwegian Bookkeeping Act',
  'krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'requires documentation to be retained for five years after the financial year.',
  'I Myntos': 'In Myntos',
  'I filen': 'In file',
  'Ikke alle dokumentene ble tatt vare på.': 'Not all documents could be archived.',
  'Ikke ferdig': 'Not finished',
  'Importer kontakter': 'Import contacts',
  'Importer og koble vedlegg': 'Import and attach documents',
  'Importer produkter': 'Import products',
  'Importerer …': 'Importing …',
  'Ingen dokumenter passer søket.': 'No documents match your search.',
  'Ingenting er ført. Rett det meldingen sier, og last opp på nytt over.':
    'Nothing was posted. Fix what the message indicates and upload again above.',
  'Ingenting nytt å føre': 'Nothing new to post',
  'Inn og ut av banken': 'In and out of the bank',
  'Kryss av minst en termin.': 'Select at least one VAT period.',
  'Kryss av terminene som ble levert fra det gamle programmet. Da står de ikke som forsinket, og Myntos sender ikke en ny melding for dem: en ny melding for en termin erstatter den forrige hos Skatteetaten. Terminene der filene har det gamle programmets mva-oppgjør er krysset av.':
    'Tick the VAT periods already submitted from the old program. They will not show as overdue and Myntos will not submit a duplicate return: a new return for a period replaces the previous one at Skatteetaten. Periods containing a VAT settlement in the imported files are pre-ticked.',
  'Kryss av terminene som ble levert fra det gamle programmet. Da står de ikke som':
    'Tick the VAT periods already submitted from the old program. They will not show as',
  'Laster opp …': 'Uploading …',
  'Lastet opp. Myntos leser filene nå.': 'Uploaded. Myntos is reading the files now.',
  'Lastet opp. Myntos leser utskriftene nå.': 'Uploaded. Myntos is reading the printouts now.',
  'Legges til i Myntos': 'Will be added to Myntos',
  'Merk som levert fra det gamle programmet': 'Mark as submitted from previous program',
  'Mva i Myntos': 'VAT in Myntos',
  'Mva i filen': 'VAT in file',
  'Mva per termin': 'VAT by period',
  'Mva-meldingene det gamle programmet leverte': 'VAT returns submitted from the old program',
  'Myntos fører regnskapet': 'Myntos is posting the books',
  'Myntos legger dokumentene i bilagsarkivet':
    'Myntos is adding documents to the voucher archive',
  'Myntos leser filene': 'Myntos is reading the files',
  'Myntos leser utskriftene': 'Myntos is reading the printouts',
  'Myntos tar vare på dokumentene': 'Myntos is archiving the documents',
  Måneder: 'Months',
  'Nytt år i Myntos': 'New year in Myntos',
  'Regnskapet er hentet': 'Books imported',
  'Regnskapet har ingen inngående balanse ennå. Den føres fra filen for det første året du laster opp.':
    'The books have no opening balance yet. It will be posted from the file for the first year you upload.',
  'Sammenligner …': 'Comparing …',
  'Se bilagene': 'View vouchers',
  'Se bilagene med dokument': 'View vouchers with documents',
  'Standard partstype': 'Default party type',
  'Standard: Kunder': 'Default: Customers',
  'Standard: Leverandører': 'Default: Suppliers',
  'Søk i listen': 'Search list',
  'Ta vare på resten av dokumentene': 'Archive remaining documents',
  'Ukjent feil.': 'Unknown error.',
  'Vedleggene er lagt i bilagsarkivet': 'Attachments added to voucher archive',
  'Velg en ny eksportfil fra det gamle programmet.':
    'Choose a new export file from your previous program.',
  'Velg regnskapsfilene fra det gamle programmet først.':
    'Choose the accounting files from your previous program first.',
  'Velg utskriften fra Tripletex først.': 'Choose the printout from Tripletex first.',
  'Venter …': 'Waiting …',
  'Vi fikk ikke forkastet innlesingen.': 'Could not discard the import.',
  'Vi fikk ikke forkastet utskriftene.': 'Could not discard the printouts.',
  'Vi fikk ikke lagt vedleggene i bilagsarkivet.':
    'Could not add attachments to the voucher archive.',
  'Vi fikk ikke lastet opp filene.': 'Could not upload the files.',
  'Vi fikk ikke lastet opp utskriftene.': 'Could not upload the printouts.',
  'Vi fikk ikke merket terminene.': 'Could not mark the periods.',
  'Vi fikk ikke sammenlignet.': 'Could not run the comparison.',
  'Vi fikk ikke startet føringen.': 'Could not start posting.',
  'Åpne Inngående balanse': 'Open Opening balance',
  'Øverst i eksporten': 'Root of export',
  'å betale': 'payable',
  'til gode': 'refundable',
  '(ikke i Myntos)': '(not in Myntos)',
  Forkast: 'Discard',
  Forskjell: 'Difference',
  Regnskap: 'Accounting',
  'Tripletex-vedlegg': 'Tripletex attachments',
  Bilagsarkiv: 'Voucher archive',
  'Kunder / leverandører': 'Customers / suppliers',
  Produkter: 'Products',
  'Bank (camt.053)': 'Bank (camt.053)',
  'EHF-faktura': 'EHF invoice',
  'Ikke gjenkjent': 'Unrecognised',
  'låst med passord': 'password-protected',
  'større enn 100 MB': 'larger than 100 MB',
  'over det Myntos tar fra en eksport': 'above the limit Myntos archives from a single export',
  'kunne ikke pakkes ut': 'could not be extracted',
  'bilag får vedleggene sine': 'vouchers will receive their attachments',
  'bilag har dokumentet fra før': 'vouchers already have the document',
  'bilag har ingen vedlegg': 'vouchers have no attachments',
  'bilag finnes ikke i Myntos': 'vouchers do not exist in Myntos',
  'bilag er for store': 'vouchers are too large',
  'dokumenter tas vare på': 'documents will be archived',
  'fil tas ikke vare på': 'file will not be archived',
  'filer tas ikke vare på': 'files will not be archived',
  'kontoer legges til i kontoplanen': 'accounts will be added to the chart of accounts',
  'kunder og leverandører legges til': 'customers and suppliers will be added',
  'avdelinger og produkter legges til': 'departments and products will be added',
  'ikke noe mva-oppgjør i filene': 'no VAT settlement in files',
  'termin er merket': 'period is marked',
  'terminer er merket': 'periods are marked',
  'annet program. Du ser dem under Mva-melding, der merkingen også kan angres.':
    'another program. You can view them under VAT return, where this can also be undone.',
  'dermed føre dette.': 'thereby post this.',
  'ikke slettes: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter':
    'be deleted: the Norwegian Bookkeeping Act requires retention for five years after',
  'programmets mva-oppgjør er krysset av.': 'program\'s VAT settlement are ticked.',
  'regnskapsåret.': 'the financial year.',
  'årene under Årsavslutning, eldste først.': 'the years under Year-end closing, oldest first.',

  // /tidligere-program/ — Portable regnskapsdump (Kronel & Myntos)
  'Myntos (regnskapsdump)': 'Myntos (accounting dump)',
  'Fra søsterprogrammet uten KI': 'From our AI-free sister program',
  'Flytt fra Kronel': 'Move from Kronel',
  'Last opp en regnskapsdump (': 'Upload an accounting dump (',
  ') fra Kronel. Kontoplan, parter, produkter, bilag og alle bilagsbilder og PDF-er hentes inn samlet, helt uten SAF-T.':
    ') from Kronel. Chart of accounts, parties, products, vouchers, and all receipt images and PDFs are imported together, completely without SAF-T.',
  'Kronel regnskapsdump (.zip)': 'Kronel accounting dump (.zip)',
  'Les inn fra Kronel': 'Import from Kronel',
  'Gjenopprett eller flytt mellom selskaper': 'Restore or move between companies',
  'Importer Myntos-dump': 'Import Myntos dump',
  ') eksportert fra Myntos under SAF-T. Alle bilag, vedlegg (PDF og bilder), produkter og fakturaer leses inn og vises før noe føres.':
    ') exported from Myntos under SAF-T. All vouchers, attachments (PDFs and images), products, and invoices are read and previewed before anything is posted.',
  'Myntos regnskapsdump (.zip)': 'Myntos accounting dump (.zip)',
  'Les inn Myntos-dump': 'Import Myntos dump',
  'Kronel regnskapsdump (ZIP)': 'Kronel accounting dump (ZIP)',
  'Myntos regnskapsdump (ZIP)': 'Myntos accounting dump (ZIP)',
  'Støttede programmer og eksportformater (20 regnskapsprogrammer)':
    'Supported programs and export formats (20 accounting programs)',
  'Regnskapsdump (ZIP med PDF-er, bilder, fakturaer og regnskapsdata) eller SAF-T (ZIP/XML).':
    'Accounting dump (ZIP with PDFs, images, invoices, and ledger data) or SAF-T (ZIP/XML).',
  'Myntos regnskapsdump (ZIP med PDF-er, bilder, fakturaer, produkter og regnskapsdata).':
    'Myntos accounting dump (ZIP with PDFs, images, invoices, products, and ledger data).',
  'Velg en Kronel regnskapsdump (.zip) først.': 'Choose a Kronel accounting dump (.zip) first.',
  'Velg en Myntos regnskapsdump (.zip) først.': 'Choose a Myntos accounting dump (.zip) first.',
  'Velg en regnskapsdump som ZIP-fil (.zip).': 'Choose an accounting dump as a ZIP file (.zip).',
  'Lastet opp. Myntos leser regnskapsdumpen nå.':
    'Uploaded. Myntos is reading the accounting dump now.',
  'Vi fikk ikke lastet opp regnskapsdumpen.': 'Could not upload the accounting dump.',
  'bilagsvedlegg legges rett på bilagene': 'voucher attachments will be bound directly onto vouchers',
  'produkter i dumpen': 'products in the dump',
  'PDF-er og kvitteringsbilder': 'PDFs and receipt images',
  'Kobles automatisk til hvert bilag': 'Automatically attached to each voucher',
  Produktregister: 'Product register',
  'Nye produkter legges til automatisk': 'New products are added automatically',
  'Bilagsvedleggene (PDF og bilder) kobles automatisk rett på hvert bilag i bilagsarkivet. Øvrige dokumenter som fakturaer, rapporter og vedlegg tas vare på under «Dokumenter fra eksporten» på denne siden.':
    'Voucher attachments (PDFs and images) are automatically bound directly onto each voucher in the voucher archive. Other documents such as invoices, reports, and files are preserved under "Documents from the export" on this page.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
