/**
 * What the import VAT of a customs declaration is calculated from, in words and as
 * the values the form sends.
 *
 * The basis is the value of the goods plus duty and other import charges
 * (mval. § 4-11). Freight is not added: freight to Norway is normally inside the
 * value already. An amount that mixes duty and freight is therefore a question to
 * the person, never something this code splits.
 */

import { isZeroDecimal, normaliseAmount } from '../amount';
import type {
  CreateCustomsDeclarationPayload,
  CustomsDeclaration,
  CustomsImportRow,
  CustomsMvaCode,
  CustomsVatBasisPayload,
} from '../api_skatt_ekstra';
import { kroner } from '../format';
import { t } from '../i18n';
import { formatOre } from '../likviditet';
import { parseNorwegianAmount } from '../number_parse';

type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

/** What the person typed, field by field. An empty field is an empty string. */
export interface TypedAmounts {
  value: string;
  charges: string;
  freight: string;
  ownBasis: string;
}

/**
 * Parse a canonical API decimal string into exact integer øre (BigInt) with
 * `allowThousandsDot: false` and `-0` normalized to `0n`.
 */
function parseCanonicalOre(raw: string): bigint {
  const norm = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (norm === null) return 0n;
  const negative = norm.startsWith('-');
  const unsigned = negative ? norm.slice(1) : norm;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = (fracPart + '00').slice(0, 2);
  const magnitude = BigInt(wholePart || '0') * 100n + BigInt(fracPadded);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** The typed amount as the API reads it, or `null` when it is not a usable amount. */
function amount(raw: string): string | null {
  const read = normaliseAmount(raw.trim());
  if (read === null) return null;
  if (isZeroDecimal(read)) return '0';
  return read.startsWith('-') ? null : read;
}

export function isPositive(value: string | null): boolean {
  return value !== null && parseCanonicalOre(value) > 0n;
}

export function declarationAmounts(
  typed: TypedAmounts,
): Parsed<
  Pick<
    CreateCustomsDeclarationPayload,
    'customs_value_nok' | 'import_charges_nok' | 'freight_nok' | 'vat_basis_nok'
  >
> {
  const value = amount(typed.value);
  if (value === null || !isPositive(value)) {
    return {
      ok: false,
      error: t('Oppgi en gyldig tollverdi i NOK.', 'Enter a valid customs value in NOK.'),
    };
  }
  const charges = amount(typed.charges);
  if (charges === null) return { ok: false, error: chargesError() };
  const freight = amount(typed.freight);
  if (freight === null) {
    return {
      ok: false,
      error: t('Frakt må være et gyldig beløp.', 'Freight must be a valid amount.'),
    };
  }
  const amounts = { customs_value_nok: value, import_charges_nok: charges, freight_nok: freight };
  if (typed.ownBasis.trim() === '') return { ok: true, value: amounts };
  const ownBasis = amount(typed.ownBasis);
  if (!isPositive(ownBasis)) return { ok: false, error: ownBasisError() };
  return { ok: true, value: { ...amounts, vat_basis_nok: ownBasis ?? undefined } };
}

function chargesError(): string {
  return t(
    'Toll og andre avgifter må være et gyldig beløp.',
    'Duty and other charges must be a valid amount.',
  );
}

function ownBasisError(): string {
  return t(
    'Eget mva-grunnlag må være et beløp større enn null.',
    'Your own VAT basis must be more than zero.',
  );
}

/** The sum under the form while it is being filled in, or `''` until there is a value. */
export function basisPreview(typed: TypedAmounts): string {
  const read = declarationAmounts(typed);
  if (!read.ok) return '';
  const { customs_value_nok: value, import_charges_nok: charges, vat_basis_nok: own } = read.value;
  if (own !== undefined) {
    return t(`Mva-grunnlag: ${kroner(own)}, som oppgitt`, `VAT basis: ${kroner(own)}, as entered`);
  }
  if (charges === undefined || !isPositive(charges)) {
    return t(`Mva-grunnlag: ${kroner(value)}`, `VAT basis: ${kroner(value)}`);
  }
  const sum = kroner(formatOre(parseCanonicalOre(value) + parseCanonicalOre(charges)));
  return t(
    `Mva-grunnlag: ${kroner(value)} + ${kroner(charges)} = ${sum}`,
    `VAT basis: ${kroner(value)} + ${kroner(charges)} = ${sum}`,
  );
}

/** How a registered declaration's basis was made up, or `''` when it is the value alone. */
export function basisBreakdown(item: CustomsDeclaration): string {
  switch (item.vat_basis_source) {
    case 'oppgitt':
      return t('oppgitt som eget grunnlag', 'entered as its own basis');
    case 'uten_avgifter':
      return t('bare verdien, uten toll og avgifter', 'the value only, without duty and charges');
    case 'uavklart':
      return '';
    case 'beregnet':
      return sumOfParts(item.customs_value_nok, item.import_charges_nok);
  }
}

function sumOfParts(value: string, charges: string | null): string {
  if (charges === null || !isPositive(charges)) return '';
  return t(
    `verdi ${kroner(value)} + avgifter ${kroner(charges)}`,
    `value ${kroner(value)} + charges ${kroner(charges)}`,
  );
}

/** The same for a row in a file that is previewed or just imported. */
export function importRowBreakdown(row: CustomsImportRow): string {
  if (row.vat_basis_nok === null || row.customs_value_nok === null) return '';
  const parts = parseCanonicalOre(row.customs_value_nok) + parseCanonicalOre(row.import_charges_nok ?? '0');
  return parts === parseCanonicalOre(row.vat_basis_nok)
    ? sumOfParts(row.customs_value_nok, row.import_charges_nok)
    : t('oppgitt i filen', 'given in the file');
}

/** What an imported row still needs said about it: its own message, or the open question. */
export function importRowNote(row: CustomsImportRow): string {
  const usable = row.status === 'preview' || row.status === 'imported';
  if (usable && row.vat_basis_nok === null) {
    return t(
      'Frakt og toll står som ett beløp. Du får spørsmål om hvor mye som er toll.',
      'Freight and duty are one amount. You will be asked how much of it is duty.',
    );
  }
  // «klar for import» and «registrert» say what the badge beside them already says.
  return usable && (row.message === 'klar for import' || row.message === 'registrert')
    ? ''
    : row.message;
}

/** The amount booking would post as a cost, named by what is in it. */
export function costsLabel(item: CustomsDeclaration): string {
  if (item.import_charges_nok === null) return t('frakt og toll', 'freight and duty');
  if (!isPositive(item.freight_nok)) return t('toll og avgifter', 'duty and charges');
  if (!isPositive(item.import_charges_nok)) return t('frakt', 'freight');
  return t('toll, avgifter og frakt', 'duty, charges and freight');
}

/**
 * What to send when a registered declaration's basis is corrected.
 *
 * An emptied own basis means «back to value plus charges», which the API does when
 * the charges are named again.
 */
export function basisCorrection(
  item: CustomsDeclaration,
  typed: { code: CustomsMvaCode; charges: string; ownBasis: string },
): Parsed<CustomsVatBasisPayload> {
  const payload: CustomsVatBasisPayload = {};
  if (typed.code !== item.mva_code) payload.mva_code = typed.code;

  const chargesLeftEmpty = typed.charges.trim() === '' && item.import_charges_nok === null;
  const charges = amount(typed.charges);
  if (charges === null) return { ok: false, error: chargesError() };

  if (typed.ownBasis.trim() === '') {
    if (chargesLeftEmpty) return { ok: false, error: chargesError() };
    payload.import_charges_nok = charges;
    return { ok: true, value: payload };
  }
  const ownBasis = amount(typed.ownBasis);
  if (ownBasis === null || !isPositive(ownBasis)) return { ok: false, error: ownBasisError() };
  payload.vat_basis_nok = ownBasis;
  const unchanged =
    item.import_charges_nok !== null &&
    parseCanonicalOre(item.import_charges_nok) === parseCanonicalOre(charges);
  if (!chargesLeftEmpty && !unchanged) payload.import_charges_nok = charges;
  return { ok: true, value: payload };
}
