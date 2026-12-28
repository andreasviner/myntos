/**
 * Shared English i18n helper functions used across multiple route bundles.
 */

export const NB_MONTHS: Readonly<Record<string, string>> = {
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
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

/** Translate Norwegian date/time segments (e.g. `14. jan. 2026 kl. 12:00`) to English. */
export function nbDateToEn(raw: string): string {
  return raw
    .replace(
      /(^|[\s,(])(\d{1,2})\.\s+(jan\.|feb\.|mar\.|apr\.|mai|jun\.|jul\.|aug\.|sep\.|okt\.|nov\.|des\.|januar|februar|mars|april|juni|juli|august|september|oktober|november|desember)\s+(\d{4})(?=$|[\s,.)])/gi,
      (_m, lead: string, day: string, mon: string, year: string) =>
        `${lead}${day} ${NB_MONTHS[mon.toLowerCase()] ?? mon} ${year}`,
    )
    .replace(/\s+kl\.\s+/g, ', ');
}

/** Translate shared PSD2 BankID / QR SCA status prefixes across banking & organisation bundles. */
export function translateScaPrefix(prefix: string): string {
  switch (prefix.trim()) {
    case 'Banksamtykke opprettet.':
      return 'Bank consent created.';
    case 'QR-kode oppdatert.':
      return 'QR code updated.';
    case 'Godkjenning startet.':
      return 'Approval started.';
    case 'Banken krever BankID for å bekrefte kanselleringen.':
      return 'The bank requires BankID to confirm the cancellation.';
    default:
      return prefix;
  }
}
