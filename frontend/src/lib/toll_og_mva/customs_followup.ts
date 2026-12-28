/**
 * What a booked declaration needs said about it, and what reversing it involves.
 *
 * The API marks a declaration only when the books can tell, so nothing here guesses.
 * Whether an old declaration paid too little VAT is one of the things they cannot tell:
 * its duty and freight are one amount, and only a person knows if any of it is duty.
 * The note therefore says what the VAT was calculated from, and that the question comes.
 */

import type { CustomsDeclaration } from '../api_skatt_ekstra';
import { kroner } from '../format';
import { t } from '../i18n';
import { costsLabel } from './customs_basis';

/** The API asks for this many characters (bokføringsforskriften § 5-12). */
export const MIN_REASON = 10;

export interface FollowUpNote {
  title: string;
  /** What is wrong and what to press, one sentence group per paragraph. */
  text: string[];
  /** The page to go to first when the voucher cannot be reversed here. */
  link: { href: string; label: string } | null;
  /** Whether «Reverser» helps. */
  reversible: boolean;
}

/** The note under a booked declaration, or `null` when the books show nothing wrong. */
export function followUpNote(item: CustomsDeclaration): FollowUpNote | null {
  if (item.payable_without_supplier_nok === null) return null;
  const amount = kroner(item.payable_without_supplier_nok);
  const title = t(
    `${amount} i ${costsLabel(item)} står uten leverandør`,
    `${amount} in ${costsLabel(item)} has no supplier`,
  );
  const wrong = t(
    'Beløpet står på konto 2400, Leverandørgjeld, uten at det står hvem som skal ha betalt.',
    'The amount is on account 2400, Accounts payable, without saying who is owed.',
  );
  if (item.reversal_blocked_by === 'aar_avsluttet') {
    return {
      title,
      text: [
        wrong,
        t(
          `Regnskapsåret er avsluttet, så bilaget kan ikke reverseres. Før et manuelt bilag i år i stedet: ${amount} i debet på konto 2400 uten leverandør, og i kredit på konto 2400 med den som skal ha betalt.`,
          `The financial year is closed, so the voucher cannot be reversed. Post a manual journal entry this year instead: debit ${amount} on account 2400 without a supplier, and credit account 2400 with the one who is owed.`,
        ),
      ],
      link: { href: '/manuelt-bilag/', label: 'Åpne manuelt bilag' },
      reversible: false,
    };
  }
  const locked = item.reversal_blocked_by === 'periode_laast';
  const text = [
    locked
      ? `${wrong} ${t(
          'Måneden er låst, så lås den opp først. Deretter reverserer du bilaget her og bokfører på nytt med riktig leverandør.',
          'The month is locked, so unlock it first. Then reverse the voucher here and post it again with the right supplier.',
        )}`
      : `${wrong} ${t(
          'Trykk «Reverser», og bokfør på nytt med riktig leverandør.',
          'Press “Reverse”, and post it again with the right supplier.',
        )}`,
  ];
  const basis = basisFromValueAlone(item);
  if (basis !== '') text.push(basis);
  if (item.vat_return_filed) text.push(filedReturn());
  return { title, text, link: locked ? periodLock() : null, reversible: !locked };
}

/** Said of a declaration booked before duty counted, and never as if duty was in it. */
function basisFromValueAlone(item: CustomsDeclaration): string {
  if (item.vat_basis_source !== 'uten_avgifter') return '';
  return item.mva_code === '82' || item.mva_code === '84'
    ? t(
        'Mva ble regnet av verdien alene. Var noe av beløpet toll, er det ført for lite mva. Du får spørsmål om det før du bokfører på nytt.',
        'The VAT was calculated from the value alone. If any of the amount was duty, too little VAT was posted. You are asked about it before you post again.',
      )
    : t(
        'Mva ble regnet av verdien alene. Var noe av beløpet toll, skal det med i mva-grunnlaget. Du får spørsmål om det før du bokfører på nytt.',
        'The VAT was calculated from the value alone. If any of the amount was duty, it belongs in the VAT basis. You are asked about it before you post again.',
      );
}

function filedReturn(): string {
  return t(
    'Mva-meldingen for perioden er sendt. Endrer du grunnlaget eller koden, må du også sende en ny mva-melding, som erstatter den forrige.',
    'The VAT return for the period is filed. If you change the basis or the code, you must also send a new VAT return, which replaces the previous one.',
  );
}

function periodLock(): { href: string; label: string } {
  return { href: '/perioder/', label: 'Åpne Periodelås' };
}

/** What a person should know before they reverse, or why they cannot. */
export function reversalInfo(item: CustomsDeclaration): Omit<FollowUpNote, 'title'> {
  if (item.reversal_blocked_by === 'aar_avsluttet') {
    return {
      text: [
        t(
          'Regnskapsåret er avsluttet, så bilaget kan ikke reverseres. Rett feilen med et manuelt bilag i år, eller åpne året igjen under Årsavslutning.',
          'The financial year is closed, so the voucher cannot be reversed. Correct the mistake with a manual journal entry this year, or reopen the year under Year-end closing.',
        ),
      ],
      link: { href: '/manuelt-bilag/', label: 'Åpne manuelt bilag' },
      reversible: false,
    };
  }
  if (item.reversal_blocked_by === 'periode_laast') {
    return {
      text: [
        t(
          'Måneden er låst, så lås den opp før du reverserer.',
          'The month is locked, so unlock it before you reverse.',
        ),
      ],
      link: periodLock(),
      reversible: false,
    };
  }
  const text = [
    t(
      'Reverseringen får samme dato som deklarasjonen og nuller ut mva, kostnad og gjeld. Begge bilagene blir stående i regnskapet. Etterpå kan du endre mva-grunnlaget før du bokfører på nytt.',
      'The reversal gets the same date as the declaration and cancels the VAT, the cost and the debt. Both vouchers stay in the books. Afterwards you can change the VAT basis before you post again.',
    ),
  ];
  // The note above the form has said it already.
  if (item.vat_return_filed && item.payable_without_supplier_nok === null) text.push(filedReturn());
  return { text, link: null, reversible: true };
}

/** A reason to start from when the note already says what is wrong. */
export function suggestedReason(item: CustomsDeclaration): string {
  return item.payable_without_supplier_nok === null
    ? ''
    : t('Toll og frakt manglet leverandør', 'Duty and freight had no supplier');
}

export function reasonError(reason: string): string {
  return reason.trim().length >= MIN_REASON
    ? ''
    : t(
        `Skriv hvorfor bilaget reverseres, med minst ${MIN_REASON} tegn.`,
        `Say why the voucher is reversed, in at least ${MIN_REASON} characters.`,
      );
}
