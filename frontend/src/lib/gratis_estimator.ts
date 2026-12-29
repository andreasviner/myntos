/**
 * Pure annual-cost estimator for `/gratis-regnskapsprogram/`.
 *
 * Uses only verified provider prices from `src/data/sammenligning.ts` and
 * `src/data/gratisRegnskap.ts` (all excl. VAT, NOK/year). Returns transparent
 * caveats whenever a provider does not yet support a requested capability
 * (for example ENK tax returns, payroll, or direct bank feeds) rather than
 * inventing synthetic totals.
 */

export type EstimatorCompanyForm = 'enk' | 'as' | 'holding';
export type EstimatorEmployees = 0 | 1;
export type EstimatorBankMode = 'fil' | 'direkte';

export interface EstimatorInput {
  form: EstimatorCompanyForm;
  employees: EstimatorEmployees;
  bank: EstimatorBankMode;
}

export interface EstimatorRow {
  slug: string;
  name: string;
  href: string;
  annualNok: number | null;
  priceLabelNb: string;
  priceLabelEn: string;
  noteNb: string;
  noteEn: string;
  highlight?: boolean;
  /** True when the provider covers every selected requirement without major gaps. */
  fullFit: boolean;
}

function formatNokNb(amount: number): string {
  return `${Math.round(amount).toLocaleString('nb-NO').replace(/\u00a0/g, ' ')} kr/år`;
}

function formatNokEn(amount: number): string {
  return `NOK ${Math.round(amount).toLocaleString('en-GB')}/yr`;
}

export function estimateAnnualCosts(input: EstimatorInput): EstimatorRow[] {
  const { form, employees, bank } = input;
  const isAs = form === 'as' || form === 'holding';
  const hasPayroll = employees > 0;
  const wantsDirectBank = bank === 'direkte';

  const myntosNok = wantsDirectBank ? 49 * 12 : 0;
  const easypeasyYearEnd = isAs ? 1590 : 1290;
  const reaiNok =
    form === 'holding' && !hasPayroll
      ? 500
      : hasPayroll
        ? 3000
        : form === 'enk'
          ? 1500
          : 3000;
  const fikenNok =
    219 * 12 +
    (isAs ? 1590 : 1290) +
    (wantsDirectBank ? 69 * 12 : 0) +
    (hasPayroll ? 69 * 12 : 0);
  const tripletexNok =
    199 * 12 +
    1190 +
    (wantsDirectBank ? 79 * 12 : 0) +
    (hasPayroll ? 69 * 12 : 0);

  const rows: EstimatorRow[] = [
    {
      slug: 'myntos',
      name: 'Myntos',
      href: '/priser/',
      annualNok: myntosNok,
      priceLabelNb: formatNokNb(myntosNok),
      priceLabelEn: formatNokEn(myntosNok),
      noteNb: wantsDirectBank
        ? 'Kjerneregnskap, lønn, EHF og årsoppgjør er 0 kr; KI Start (49 kr/mnd) gir direkte PSD2-bankkobling.'
        : 'Hele kjerneregnskapet, KI «Lite», Peppol EHF, lønn, filbasert bankavstemming og årsoppgjør til 0 kr.',
      noteEn: wantsDirectBank
        ? 'Core accounting, payroll, EHF, and year-end are NOK 0; AI Start (NOK 49/mo) adds live PSD2 bank sync.'
        : 'Full core accounting, "Lite" AI, Peppol EHF, payroll, file-based bank reconciliation, and year-end at NOK 0.',
      highlight: true,
      fullFit: true,
    },
    {
      slug: 'kronel',
      name: 'Kronel',
      href: '/kom-i-gang/kronel/',
      annualNok: 0,
      priceLabelNb: formatNokNb(0),
      priceLabelEn: formatNokEn(0),
      noteNb: wantsDirectBank
        ? '0 kr for alltid (100 % manuelt uten KI), men uten direkte bankkobling.'
        : '0 kr for alltid, 100 % manuelt uten KI, med mva, skattemelding og årsoppgjør.',
      noteEn: wantsDirectBank
        ? 'NOK 0 forever (100% manual without AI), but no direct bank integration.'
        : 'NOK 0 forever, 100% manual without AI, including VAT, tax return, and annual accounts.',
      fullFit: !wantsDirectBank,
    },
    {
      slug: 'gratisregnskap',
      name: 'Gratisregnskap.no',
      href: '/sammenlign/gratisregnskap/',
      annualNok: 0,
      priceLabelNb: '0 kr/år*',
      priceLabelEn: 'NOK 0/yr*',
      noteNb:
        form === 'enk'
          ? '0 kr i grunnpakke, men mangler foreløpig skattemelding for ENK (og lønn / Open Banking).'
          : hasPayroll
            ? '0 kr i grunnpakke for AS, men mangler foreløpig lønnsmodul og Open Banking.'
            : wantsDirectBank
              ? '0 kr i grunnpakke for AS, men bare filbasert bankavstemming (ikke Open Banking).'
              : '0 kr i grunnpakke for AS uten ansatte (5–12 kr/stk for B2C eFaktura/brevpost).',
      noteEn:
        form === 'enk'
          ? 'NOK 0 base plan, but currently lacks ENK tax returns (as well as payroll and Open Banking).'
          : hasPayroll
            ? 'NOK 0 base plan for AS, but currently lacks payroll and Open Banking.'
            : wantsDirectBank
              ? 'NOK 0 base plan for AS, but file-based bank reconciliation only (no Open Banking).'
              : 'NOK 0 base plan for AS without employees (NOK 5–12/item for B2C eFaktura/postal mail).',
      fullFit: form !== 'enk' && !hasPayroll && !wantsDirectBank,
    },
    {
      slug: 'easypeasy',
      name: 'Easypeasy',
      href: '/sammenlign/easypeasy/',
      annualNok: easypeasyYearEnd,
      priceLabelNb: formatNokNb(easypeasyYearEnd),
      priceLabelEn: formatNokEn(easypeasyYearEnd),
      noteNb: hasPayroll
        ? `0 kr grunnprogram inkl. bankhenting + ${formatNokNb(easypeasyYearEnd)} for årsoppgjør; lønn er ikke lansert ennå.`
        : `0 kr grunnprogram inkl. bankhenting og EHF, men årsoppgjør koster ${formatNokNb(easypeasyYearEnd)} (Autopilot KI kommer i tillegg).`,
      noteEn: hasPayroll
        ? `NOK 0 core incl. bank feed + ${formatNokEn(easypeasyYearEnd)} for year-end; payroll is not launched yet.`
        : `NOK 0 core incl. bank feed and EHF, while year-end costs ${formatNokEn(easypeasyYearEnd)} (Autopilot AI extra).`,
      fullFit: !hasPayroll,
    },
    {
      slug: 'regnio',
      name: 'Regnio',
      href: '/sammenlign/regnio/',
      annualNok: form === 'holding' ? 0 : 940,
      priceLabelNb: form === 'holding' ? '0–150 kr/år' : '0–940 kr/år',
      priceLabelEn: form === 'holding' ? 'NOK 0–150/yr' : 'NOK 0–940/yr',
      noteNb:
        form === 'holding'
          ? '0 kr helt manuelt (inntil 2 selskaper); KI-bilag (2,50 kr) og SAF-T-eksport (10 kr) koster kreditter.'
          : '0 kr helt manuelt, eller ca. 940 kr/år ved 300 KI-bilag, 12 KI-bankkjøringer, 60 e-postfakturaer og 1 SAF-T.',
      noteEn:
        form === 'holding'
          ? 'NOK 0 fully manual (up to 2 companies); AI receipts (NOK 2.50) and SAF-T export (NOK 10) use paid credits.'
          : 'NOK 0 fully manual, or approx. NOK 940/yr at 300 AI receipts, 12 AI bank runs, 60 emailed invoices, and 1 SAF-T.',
      fullFit: true,
    },
    {
      slug: 'reai',
      name: 'ReAI',
      href: '/sammenlign/reai/',
      annualNok: reaiNok,
      priceLabelNb: formatNokNb(reaiNok),
      priceLabelEn: formatNokEn(reaiNok),
      noteNb:
        form === 'holding' && !hasPayroll
          ? 'Årspakke inntil 15 bilag/år (inkl. bank, EHF og årsoppgjør); 1 500 kr/år ved 16–100 bilag.'
          : form === 'enk' && !hasPayroll
            ? 'Årspakke inntil 100 bilag/år (3 000 kr/år for inntil 300 bilag), inkl. bank og årsoppgjør.'
            : 'Årspakke inntil 300 bilag/år (4 500 kr/år for inntil 500 bilag), inkl. lønn, bank og årsoppgjør.',
      noteEn:
        form === 'holding' && !hasPayroll
          ? 'Annual tier up to 15 vouchers/yr (incl. bank, EHF, and year-end); NOK 1,500/yr for 16–100 vouchers.'
          : form === 'enk' && !hasPayroll
            ? 'Annual tier up to 100 vouchers/yr (NOK 3,000/yr up to 300), incl. bank and year-end.'
            : 'Annual tier up to 300 vouchers/yr (NOK 4,500/yr up to 500), incl. payroll, bank, and year-end.',
      fullFit: true,
    },
    {
      slug: 'tripletex',
      name: 'Tripletex (Basis)',
      href: '/sammenlign/tripletex/',
      annualNok: tripletexNok,
      priceLabelNb: `fra ${formatNokNb(tripletexNok)}`,
      priceLabelEn: `from ${formatNokEn(tripletexNok)}`,
      noteNb:
        'Basis (199 kr/mnd) + årsoppgjør (1 190 kr/år)' +
        (wantsDirectBank ? ' + bank (79 kr/mnd)' : '') +
        (hasPayroll ? ' + 1 lønnsbruker (69 kr/mnd)' : '') +
        ', før transaksjonspriser (EHF/e-post 5 kr, betaling 4 kr).',
      noteEn:
        'Basis (NOK 199/mo) + year-end (NOK 1,190/yr)' +
        (wantsDirectBank ? ' + bank (NOK 79/mo)' : '') +
        (hasPayroll ? ' + 1 payroll user (NOK 69/mo)' : '') +
        ', before transaction fees (EHF/email NOK 5, payment NOK 4).',
      fullFit: true,
    },
    {
      slug: 'fiken',
      name: 'Fiken',
      href: '/sammenlign/fiken/',
      annualNok: fikenNok,
      priceLabelNb: formatNokNb(fikenNok),
      priceLabelEn: formatNokEn(fikenNok),
      noteNb:
        `Basis (219 kr/mnd) + årsoppgjør (${isAs ? '1 590' : '1 290'} kr/år)` +
        (wantsDirectBank ? ' + bankkobling (69 kr/mnd)' : '') +
        (hasPayroll ? ' + lønn for 1 person (69 kr/mnd)' : '') +
        '.',
      noteEn:
        `Base (NOK 219/mo) + year-end (NOK ${isAs ? '1,590' : '1,290'}/yr)` +
        (wantsDirectBank ? ' + bank feed (NOK 69/mo)' : '') +
        (hasPayroll ? ' + payroll for 1 person (NOK 69/mo)' : '') +
        '.',
      fullFit: true,
    },
  ];

  return rows;
}
