/**
 * The «Mva-kode» select, as /kontantstrom/ and /manuelt-bilag/ draw it.
 *
 * It was 27 options of «86: Tjenester kjøpt fra utlandet, høy sats (25 %),
 * med fradragsrett», with the rate last, so a select as wide as its column
 * showed «1: Inngående mva, høy sa…» and hid the one thing a person checks
 * it for. The rate goes first now, and the codes are grouped by the side of
 * a trade they belong to, which is what the backend's `kind` says.
 *
 * On /kontantstrom/ the category says which side the payment is, so the other
 * side's codes are hidden rather than removed: a value set from a proposal or
 * from an entry being corrected still lands even when it is on the wrong side,
 * and the person sees it instead of the select quietly falling back to the
 * first code. Safari has not always hidden an `<option>`; there the list is
 * the whole one, grouped.
 */

import type { Direction, TaxCode, TaxCodeKind } from './api';
import { t, translateText } from './i18n';

/** The groups in the order the MVA-melding and Skatteetaten's portal show them. */
const GROUPS: readonly { kind: TaxCodeKind; label: string }[] = [
  { kind: 'utgaaende', label: 'Salg' },
  { kind: 'inngaaende', label: 'Kjøp' },
  { kind: 'omvendt', label: 'Import og omvendt avgiftsplikt' },
];

/** The rate as the descriptions write it: «25», «11,11», «0». No number is made of it. */
export function percent(value: string): string {
  const [whole = '', fraction = ''] = value.trim().split('.');
  const kept = fraction.replace(/0+$/, '');
  return kept === '' ? whole : `${whole},${kept}`;
}

/** «(25 %)» or «(11,11 %)» inside a description: the rate it was written with. */
const STATED_RATE = /\s*\(\d+(?:,\d+)?\s*%\)/;

/**
 * «1: 25 % – Inngående mva, høy sats». Code first, because that is what the
 * register and the MVA page call it; then the rate, read off `rate_percent`
 * rather than the text, since a manual voucher's rate is the one on its date.
 *
 * A zero rate is shown only where the description states one. Code 5 is
 * zero-rated and says «(0 %)»; codes 0 and 6 are outside VAT altogether, and
 * «0 %» in front of them would put them beside 5 as if they were the same.
 */
export function taxCodeLabel(code: TaxCode): string {
  const rest = code.description.replace(STATED_RATE, '').trim();
  const rate = percent(code.rate_percent);
  const showRate = rate !== '' && (rate !== '0' || STATED_RATE.test(code.description));
  // Codes 14 and 15 are VAT-only import codes: 100% of the entered amount is
  // deductible input VAT, while 25% / 15% only names the underlying tariff rate.
  // Say «ren mva» / «VAT only» up front so a closed select never misleads users.
  if (isVatOnlyTaxCode(code.code)) {
    const head = showRate
      ? t(
          `Kode ${code.code} (ren mva · ${rate} %)`,
          `Code ${code.code} (VAT only · ${rate.replace(',', '.')}%)`,
        )
      : t(`Kode ${code.code} (ren mva)`, `Code ${code.code} (VAT only)`);
    if (rest === '') return head;
    return `${head} – ${translateText(rest)}`;
  }
  const head = showRate ? `${code.code}: ${rate} %` : code.code;
  if (rest === '') return head;
  return showRate ? `${head} – ${rest}` : `${head}: ${rest}`;
}

/**
 * Whether a code of `kind` goes with a payment on `side` (a category's `books_as`).
 * Output VAT is a sale's, input VAT and reverse charge a purchase's, and a
 * code with no kind (0) is either. No side yet means every code.
 */
export function fitsSide(kind: TaxCodeKind | null | undefined, side: Direction | null): boolean {
  if (side === null || kind == null) return true;
  return (kind === 'utgaaende') === (side === 'inn');
}

export interface TaxCodeGroup {
  /** Null for the codes that stand above the groups: 0, and any the backend gave no kind. */
  kind: TaxCodeKind | null;
  label: string | null;
  codes: TaxCode[];
}

/** The codes in their groups, each keeping the order the backend sent. Empty groups are left out. */
export function taxCodeGroups(codes: readonly TaxCode[]): TaxCodeGroup[] {
  const groups: TaxCodeGroup[] = [
    { kind: null, label: null, codes: codes.filter((code) => code.kind == null) },
    ...GROUPS.map(({ kind, label }) => ({
      kind,
      label,
      codes: codes.filter((code) => code.kind === kind),
    })),
  ];
  return groups.filter((group) => group.codes.length > 0);
}

/** Fill a select with the codes, grouped. Whatever it held is gone; set `value` after. */
export function fillTaxSelect(select: HTMLSelectElement, codes: readonly TaxCode[]): void {
  select.replaceChildren();
  for (const group of taxCodeGroups(codes)) {
    let parent: HTMLSelectElement | HTMLOptGroupElement = select;
    if (group.label !== null) {
      parent = document.createElement('optgroup');
      parent.label = group.label;
      if (group.kind !== null) parent.dataset.kind = group.kind;
      select.append(parent);
    }
    for (const code of group.codes) {
      const node = document.createElement('option');
      node.value = code.code;
      node.textContent = taxCodeLabel(code);
      parent.append(node);
    }
  }
}

/**
 * Show only the groups for `side`, or all of them for null. When `noVatOnly`
 * is true (for example balance-sheet settlements on 1500/2400 that never carry
 * VAT), hide every grouped VAT section so only code 0 remains selectable. On
 * the options as well as their group, because a browser that draws its own list
 * may skip a hidden group's label and still list what is in it.
 */
export function narrowTaxSelect(
  select: HTMLSelectElement,
  side: Direction | null,
  noVatOnly = false,
): void {
  for (const group of select.querySelectorAll<HTMLOptGroupElement>('optgroup[data-kind]')) {
    const visible = !noVatOnly && fitsSide(group.dataset.kind as TaxCodeKind, side);
    group.hidden = !visible;
    for (const node of group.querySelectorAll('option')) node.hidden = !visible;
  }
}

/** SAF-T import VAT-only codes where 100% of the entered amount is deductible input VAT. */
export const VAT_ONLY_CODES = new Set(['14', '15']);

/** Whether `code` is a VAT-only import code (`14` or `15`), where the entire amount is VAT. */
export function isVatOnlyTaxCode(code: string | null | undefined): boolean {
  return code != null && VAT_ONLY_CODES.has(code.trim());
}

/** Label for an entry's amount input, switching to «MVA-beløp (kr)» for VAT-only codes 14/15. */
export function amountLabelForTaxCode(code: string | null | undefined): string {
  return isVatOnlyTaxCode(code)
    ? t('MVA-beløp (kr)', 'VAT amount (NOK)')
    : t('Beløp inkl. mva', 'Amount incl. VAT');
}

/**
 * Plain-language hint explaining VAT-only import codes (`14` / `15`), where the
 * entire entered amount is pure deductible input VAT on account 2710.
 */
export function vatOnlyHint(code: string | null | undefined): string | null {
  switch (code?.trim()) {
    case '14':
      return t(
        'Kode 14 (ren mva · 25 %): hele beløpet du skriver inn føres som 100 % fradragsberettiget ' +
          'inngående mva (konto 2710). Brukes bare på selve innførselsmva-linjen fra tollpass eller speditør.',
        'Code 14 (VAT only · 25%): the entire amount you enter is posted as 100% deductible input ' +
          'VAT (account 2710). Use only for the import VAT line from customs or a freight forwarder.',
      );
    case '15':
      return t(
        'Kode 15 (ren mva · 15 %): hele beløpet du skriver inn føres som 100 % fradragsberettiget ' +
          'inngående mva (konto 2710). Brukes bare på selve innførselsmva-linjen fra tollpass eller speditør (matvarer).',
        'Code 15 (VAT only · 15%): the entire amount you enter is posted as 100% deductible input ' +
          'VAT (account 2710). Use only for the import VAT line from customs or a freight forwarder (food).',
      );
    default:
      return null;
  }
}

/** Combined contextual hint for either VAT-only import codes (`14`/`15`) or reverse-charge codes. */
export function taxCodeHint(code: string | null | undefined): string | null {
  return vatOnlyHint(code) ?? reverseChargeHint(code);
}

/** SAF-T reverse-charge codes with full deduction right (output + input VAT cancel out to 0 kr net). */
export const DEDUCTIBLE_REVERSE_CHARGE_CODES = new Set(['81', '83', '86', '88', '91']);

/** SAF-T reverse-charge codes without deduction right (VAT is owed to Skatteetaten and added to cost). */
export const NON_DEDUCTIBLE_REVERSE_CHARGE_CODES = new Set(['82', '84', '87', '89', '92']);

/** Whether `code` is a deductible reverse-charge VAT code whose output and input VAT cancel out. */
export function isDeductibleReverseCharge(code: string | null | undefined): boolean {
  return code != null && DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code);
}

/** Whether `code` is a non-deductible reverse-charge VAT code (owed to Skatteetaten). */
export function isNonDeductibleReverseCharge(code: string | null | undefined): boolean {
  return code != null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code);
}

/**
 * Plain-language hint explaining reverse-charge VAT when a user selects a reverse-charge code.
 *
 * Returns null for domestic and zero codes so routine VAT selection stays uncluttered.
 */
export function reverseChargeHint(code: string | null | undefined): string | null {
  switch (code) {
    case '86':
      return t(
        'Kode 86 (omvendt avgiftsplikt): brukes på fjernleverbare tjenester fra utlandet uten mva på ' +
          'fakturaen (for eksempel programvare, skytjenester og annonsering). Utgående og inngående ' +
          '25 % mva går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen slik loven krever.',
        'Code 86 (reverse charge): used for remote services bought from abroad with 0% VAT on the ' +
          'invoice (for example software, cloud services, and advertising). Output and deductible input ' +
          '25% VAT cancel out (0 NOK extra to pay), while reporting correctly on the VAT return as required by law.',
      );
    case '87':
      return t(
        'Kode 87 (omvendt avgiftsplikt uten fradrag): brukes ved kjøp av tjenester fra utlandet uten ' +
          'fradragsrett. 25 % mva legges til kostnaden og betales til Skatteetaten.',
        'Code 87 (reverse charge without deduction): used for remote services bought from abroad without ' +
          'VAT deduction rights. 25% VAT is added to the cost and paid to Skatteetaten.',
      );
    case '88':
      return t(
        'Kode 88 (omvendt avgiftsplikt, lav sats 12 %, med fradrag): brukes på utenlandske tjenester ' +
          'med 12 % sats. Utgående og inngående 12 % mva går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen.',
        'Code 88 (reverse charge, 12% reduced rate, deductible): used for services from abroad at the ' +
          '12% rate. Output and input 12% VAT cancel out (0 NOK extra to pay) and are reported on the VAT return.',
      );
    case '89':
      return t(
        'Kode 89 (omvendt avgiftsplikt, lav sats 12 %, uten fradrag): 12 % mva beregnes og betales til Skatteetaten.',
        'Code 89 (reverse charge, 12% reduced rate, non-deductible): 12% VAT is calculated and paid to Skatteetaten.',
      );
    case '81':
    case '83': {
      const rate = code === '81' ? '25' : '15';
      return t(
        `Kode ${code} (innførsel av varer, ${rate} % med fradrag): brukes ved vareimport etter tolldeklarasjon. Utgående og inngående ${rate} % mva går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen.`,
        `Code ${code} (import of goods, ${rate}% deductible): used for goods imports from a customs declaration. Output and input ${rate}% VAT cancel out (0 NOK extra to pay) and are reported on the VAT return.`,
      );
    }
    case '82':
    case '84': {
      const rate = code === '82' ? '25' : '15';
      return t(
        `Kode ${code} (innførsel av varer, ${rate} % uten fradrag): ${rate} % innførselsmva beregnes og betales til Skatteetaten.`,
        `Code ${code} (import of goods, ${rate}% non-deductible): ${rate}% import VAT is calculated and paid to Skatteetaten.`,
      );
    }
    case '85':
      return t(
        'Kode 85 (innførsel av varer uten mva): brukes ved avgiftsfri vareimport som likevel skal innberettes på mva-meldingen (0 % mva).',
        'Code 85 (VAT-free import of goods): used for zero-rated goods imports that must still be reported on the VAT return (0% VAT).',
      );
    case '91':
      return t(
        'Kode 91 (omvendt avgiftsplikt, klimakvoter og gull, med fradrag): utgående og inngående 25 % mva går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen.',
        'Code 91 (domestic reverse charge, carbon credits/gold, deductible): output and input 25% VAT cancel out (0 NOK extra to pay) and are reported on the VAT return.',
      );
    case '92':
      return t(
        'Kode 92 (omvendt avgiftsplikt, klimakvoter og gull, uten fradrag): 25 % mva beregnes og betales til Skatteetaten.',
        'Code 92 (domestic reverse charge, carbon credits/gold, non-deductible): 25% VAT is calculated and paid to Skatteetaten.',
      );
    default:
      return null;
  }
}
