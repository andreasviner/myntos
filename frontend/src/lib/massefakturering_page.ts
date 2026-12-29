/**
 * Pure presentation and payload helpers extracted from `massefakturering.astro`.
 *
 * Handles private vs. business customer classification in mass invoicing
 * (required from 1 January 2027 so clubs, landlords, and associations can
 * invoice private members without org.nr. cleanly) plus inkasso summary rendering.
 */

import { formatOreBigInt, normaliseAmount, parseOreBigInt } from './amount';
import type {
  CustomerGroup,
  CustomerGroupMember,
  DueAutoPurringItem,
  InkassoExportBundle,
  MassInvoiceLineInput,
  MassInvoiceResult,
  PublicDocument,
  RunAutoPurringResult,
} from './api_portal';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import { reminderKindLabel, summarizeInkassoCases } from './portal';

// Strip path separators, filesystem-reserved chars, ASCII/C1 controls, and
// Unicode bidi override/isolate controls (prevents RLO extension spoofing).
const UNSAFE_FILENAME_CHARS_RE =
  /[/\\:*?"<>|\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+/g;
const MAX_DOWNLOAD_FILENAME_LENGTH = 200;
const POSITIVE_DECIMAL_RE = /^\+?\d+(?:\.\d+)?$/;
const NON_ZERO_DIGIT_RE = /[1-9]/;

/** Strip path separators, control/bidi characters, and leading/trailing dots from a download filename. */
export function sanitizeDownloadFilename(
  raw: string | null | undefined,
  fallback: string,
): string {
  const cleaned = (raw ?? '')
    .trim()
    .replace(UNSAFE_FILENAME_CHARS_RE, '-')
    .replace(/^\.+/, '')
    .replace(/[. ]+$/, '')
    .slice(0, MAX_DOWNLOAD_FILENAME_LENGTH);
  return cleaned === '' ? fallback : cleaned;
}

/** Exact string check that a canonical decimal is strictly greater than zero (no floats). */
export function isPositiveDecimal(raw: string | null | undefined): boolean {
  if (raw === null || raw === undefined) return false;
  const trimmed = raw.trim();
  return POSITIVE_DECIMAL_RE.test(trimmed) && NON_ZERO_DIGIT_RE.test(trimmed);
}

/** Exact string check that a canonical decimal is zero or greater (no floats). */
export function isNonNegativeDecimal(raw: string | null | undefined): boolean {
  if (raw === null || raw === undefined) return false;
  return POSITIVE_DECIMAL_RE.test(raw.trim());
}

/** Detect whether a public portal document is a credit note in Norwegian or English. */
export function isPublicCreditNote(
  doc: Pick<PublicDocument, 'document_kind' | 'document_subtitle'>,
): boolean {
  if (doc.document_kind !== 'faktura') return false;
  const sub = doc.document_subtitle.trim().toLowerCase();
  return sub === 'kreditnota' || sub === 'credit note';
}

export type MassefaktureringTab = 'grupper' | 'purreplan' | 'utsendelse';

/** Resolve a URL hash (e.g. `#purreplan` from `/organisasjon/#tilpasning`) to a workspace tab. */
export function tabFromMassefaktureringHash(hash: string): MassefaktureringTab | null {
  const key = hash.replace(/^#/, '').trim().toLowerCase();
  if (key === 'grupper' || key === 'panel-grupper') return 'grupper';
  if (key === 'purreplan' || key === 'panel-purreplan') return 'purreplan';
  if (key === 'utsendelse' || key === 'panel-utsendelse') return 'utsendelse';
  return null;
}

/** Parse and validate a payment terms day count (0..365), returning `fallback` when blank. */
export function parsePaymentTermsDays<T extends number | null>(
  raw: string,
  fallback: T,
): { ok: true; value: number | T } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: fallback };
  if (!/^\d+$/.test(trimmed)) {
    return {
      ok: false,
      error: t(
        'Betalingsfrist må være et helt antall dager mellom 0 og 365.',
        'Payment terms must be a whole number of days between 0 and 365.',
      ),
    };
  }
  const parsed = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(parsed) || parsed < 0 || parsed > 365) {
    return {
      ok: false,
      error: t(
        'Betalingsfrist må være et helt antall dager mellom 0 og 365.',
        'Payment terms must be a whole number of days between 0 and 365.',
      ),
    };
  }
  return { ok: true, value: parsed };
}

/** Build an accurate status message after running due auto-purringer. */
export function formatRunAutoPurringResult(res: RunAutoPurringResult): {
  message: string;
  tone: 'ok' | 'error';
} {
  const emailErrors = res.created.filter((item) => Boolean(item.email_error)).length;
  const skipped = res.skipped_document_ids.length;
  if (res.created_count === 0) {
    return {
      message:
        skipped > 0
          ? t(
              `Ingen nye varsler ble opprettet (${skipped} hoppet over).`,
              `No new notices were created (${skipped} skipped).`,
            )
          : t('Ingen forfalte varsler å opprette.', 'No due notices to create.'),
      tone: 'error',
    };
  }
  const parts: string[] = [
    t(
      `Opprettet ${res.created_count} varsler med arkivert PDF.`,
      `Created ${res.created_count} ${res.created_count === 1 ? 'notice' : 'notices'} with archived PDF.`,
    ),
  ];
  if (skipped > 0) {
    parts.push(t(`${skipped} hoppet over.`, `${skipped} skipped.`));
  }
  if (emailErrors > 0) {
    parts.push(
      t(
        `${emailErrors} e-postutsendinger feilet (se E-postlogg).`,
        `${emailErrors} ${emailErrors === 1 ? 'email failed' : 'emails failed'} (see Email log).`,
      ),
    );
  }
  return { message: parts.join(' '), tone: emailErrors > 0 ? 'error' : 'ok' };
}

/** Sum canonical decimal amount strings using exact BigInt øre arithmetic (no floats). */
export function sumDecimalAmounts(...values: readonly string[]): string {
  let totalOre = 0n;
  for (const val of values) {
    totalOre += parseOreBigInt(val);
  }
  return formatOreBigInt(totalOre);
}

/** Parse `<select id="mass-buyer-is-business">` into `boolean | null`. */
export function parseMassBuyerTypeSelect(raw: string): boolean | null {
  if (raw === 'false') return false;
  if (raw === 'true') return true;
  return null;
}

/** Short suffix shown next to a customer group member without an org.nr. */
export function formatMemberClassificationSuffix(
  member: Pick<CustomerGroupMember, 'orgnr' | 'is_business'>,
): string {
  if (member.orgnr) return '';
  if (member.is_business === false) return t(' · Privat', ' · Private');
  if (member.is_business === true) return t(' · Bedrift', ' · Business');
  return t(' · Uten org.nr.', ' · No org. no.');
}

/**
 * Inspect the selected group's members without an org.nr. and return an
 * actionable hint when any of them are unclassified (so users can pick
 * "Privatperson" before creating drafts).
 */
export function describeMassGroupBuyerStatus(
  group: CustomerGroup | undefined,
  selectedOverride: boolean | null,
): string {
  if (!group || group.members.length === 0) return '';
  const withoutOrgnr = group.members.filter((m) => !m.orgnr);
  if (withoutOrgnr.length === 0) return '';
  const privateCount = withoutOrgnr.filter((m) => m.is_business === false).length;
  const unsetCount = withoutOrgnr.filter((m) => m.is_business == null).length;

  if (unsetCount > 0 && selectedOverride === null) {
    return t(
      `${unsetCount} kunde(r) i gruppen mangler org.nr. og kundetype. Velg «Privatperson / forbruker» over hvis de er privatkunder (f.eks. medlemmer eller leietakere), ellers merkes utkastene som bedrift.`,
      `${unsetCount} customer(s) in this group lack an org. no. and customer type. Choose "Private consumer" above if they are private individuals (e.g. members or tenants), otherwise drafts default to business.`,
    );
  }
  if (unsetCount > 0 && selectedOverride === false) {
    return t(
      `${unsetCount} kunde(r) uten org.nr. og kundetype faktureres som privatperson (og ${privateCount} er allerede merket privat).`,
      `${unsetCount} customer(s) without an org. no. and customer type will be invoiced as private consumers (${privateCount} already marked private).`,
    );
  }
  if (privateCount > 0) {
    return t(
      `${privateCount} kunde(r) i gruppen er merket som privatperson og faktureres uten krav om org.nr.`,
      `${privateCount} customer(s) in this group are marked as private consumers and will be invoiced without an org. no. requirement.`,
    );
  }
  return '';
}

/** Format the confirmation banner text after creating mass invoice drafts. */
export function formatMassInvoiceResultMessage(res: MassInvoiceResult): string {
  const privateCount = res.drafts.filter((d) => d.buyer_is_business === false).length;
  if (privateCount > 0) {
    return t(
      `Opprettet ${res.draft_count} fakturautkast for «${res.group_name}» (${privateCount} som privatperson, samlet ${kroner(res.total_gross)}).`,
      `Created ${res.draft_count} invoice drafts for "${res.group_name}" (${privateCount} as private consumer, total ${kroner(res.total_gross)}).`,
    );
  }
  return t(
    `Opprettet ${res.draft_count} fakturautkast for «${res.group_name}» (samlet ${kroner(res.total_gross)}).`,
    `Created ${res.draft_count} invoice drafts for "${res.group_name}" (total ${kroner(res.total_gross)}).`,
  );
}

/** Render the inkasso summary KPI tiles and table rows into the provided DOM nodes. */
export function renderInkassoBundleIntoDom(
  bundle: InkassoExportBundle,
  summaryEl: HTMLElement,
  tbody: HTMLElement,
): void {
  const stats = summarizeInkassoCases(bundle.cases);
  summaryEl.replaceChildren();
  const tiles: [string, string][] = [
    [t('Forfalte saker', 'Overdue cases'), String(stats.totalCases)],
    [t('Klare for inkasso', 'Ready for collection'), String(stats.readyCount)],
    [t('Rest hovedstol', 'Remaining principal'), kroner(bundle.total_principal)],
    [t('Totalt krav', 'Total claim'), kroner(bundle.total_claim)],
  ];
  for (const [label, value] of tiles) {
    const tile = document.createElement('div');
    tile.className = 'summary-tile';
    const lbl = document.createElement('span');
    lbl.className = 'summary-label';
    lbl.textContent = label;
    const val = document.createElement('span');
    val.className = 'summary-val';
    val.textContent = value;
    tile.append(lbl, val);
    summaryEl.append(tile);
  }

  tbody.replaceChildren();
  for (const c of bundle.cases) {
    const tr = document.createElement('tr');
    const tdNo = document.createElement('td');
    tdNo.setAttribute('data-no-translate', '');
    tdNo.textContent = c.document_number;
    const tdDebtor = document.createElement('td');
    const debtorName = document.createElement('span');
    debtorName.setAttribute('data-no-translate', '');
    debtorName.textContent = c.debtor_name;
    tdDebtor.append(debtorName);
    if (c.debtor_orgnr) {
      const sub = document.createElement('span');
      sub.className = 'cell-sub';
      sub.textContent = t(`Org.nr. ${c.debtor_orgnr}`, `Org. no. ${c.debtor_orgnr}`);
      tdDebtor.append(sub);
    }
    const tdPrincipal = document.createElement('td');
    tdPrincipal.className = 'num';
    tdPrincipal.textContent = kroner(c.remaining_principal);
    const tdExtras = document.createElement('td');
    tdExtras.className = 'num';
    tdExtras.textContent = kroner(
      sumDecimalAmounts(c.booked_fees, c.booked_interest, c.accrued_unbilled_interest),
    );
    const tdClaim = document.createElement('td');
    tdClaim.className = 'num';
    tdClaim.textContent = kroner(c.total_claim_amount);
    const tdReady = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'row-badge';
    badge.dataset.tone = c.ready_for_inkasso ? 'ok' : 'warn';
    badge.textContent = c.ready_for_inkasso ? t('Klar', 'Ready') : t('Ikke klar', 'Not ready');
    tdReady.append(badge);
    if (c.warnings.length > 0) {
      const warn = document.createElement('span');
      warn.className = 'cell-sub';
      warn.textContent = c.warnings[0] ?? '';
      tdReady.append(warn);
    }
    tr.append(tdNo, tdDebtor, tdPrincipal, tdExtras, tdClaim, tdReady);
    tbody.append(tr);
  }
}

export interface RawMassInvoiceLine {
  description: string;
  quantity: string;
  unit_price: string;
  tax_code: string;
}

/** Validate and normalize mass-invoice line rows without silently dropping or zeroing priced rows. */
export function parseMassInvoiceLines(
  rows: readonly RawMassInvoiceLine[],
  defaultTaxCode = '3',
): { ok: true; lines: MassInvoiceLineInput[] } | { ok: false; error: string } {
  const lines: MassInvoiceLineInput[] = [];
  for (const row of rows) {
    const desc = row.description.trim();
    const rawQty = row.quantity.trim();
    const rawPrice = row.unit_price.trim();
    if (!desc) {
      if (rawPrice !== '') {
        return {
          ok: false,
          error: t(
            'Fyll inn beskrivelse på alle fakturalinjer med pris.',
            'Enter a description on all invoice lines with a price.',
          ),
        };
      }
      continue;
    }
    if (rawQty === '' || rawPrice === '') {
      return {
        ok: false,
        error: t(
          'Kontroller antall og pris på fakturalinjene.',
          'Check the quantity and price on the invoice lines.',
        ),
      };
    }
    const qty = normaliseAmount(rawQty, 6);
    const price = normaliseAmount(rawPrice, 4);
    if (
      qty === null ||
      price === null ||
      !isPositiveDecimal(qty) ||
      !isNonNegativeDecimal(price)
    ) {
      return {
        ok: false,
        error: t(
          'Kontroller antall og pris på fakturalinjene.',
          'Check the quantity and price on the invoice lines.',
        ),
      };
    }
    lines.push({
      description: desc,
      quantity: qty,
      unit_price: price,
      tax_code: row.tax_code || defaultTaxCode,
    });
  }
  if (lines.length === 0) {
    return {
      ok: false,
      error: t(
        'Legg inn minst en fakturalinje med beskrivelse og pris.',
        'Add at least one invoice line with a description and price.',
      ),
    };
  }
  return { ok: true, lines };
}

/** Render due auto-purring preview rows into the table body. */
export function renderDuePreviewRows(
  items: readonly DueAutoPurringItem[],
  tbody: HTMLElement,
): void {
  tbody.replaceChildren();
  for (const item of items) {
    const tr = document.createElement('tr');
    const tdNo = document.createElement('td');
    tdNo.setAttribute('data-no-translate', '');
    tdNo.textContent = item.document_number;
    const tdBuyer = document.createElement('td');
    tdBuyer.setAttribute('data-no-translate', '');
    tdBuyer.textContent = item.buyer_name;
    const tdDue = document.createElement('td');
    tdDue.textContent = isoDate(item.due_date);
    const tdDays = document.createElement('td');
    tdDays.className = 'num';
    tdDays.textContent = String(item.days_overdue);
    const tdKind = document.createElement('td');
    tdKind.textContent = reminderKindLabel(item.recommended_kind);
    const tdFee = document.createElement('td');
    tdFee.className = 'num';
    tdFee.textContent = kroner(item.fee_amount);
    const tdInt = document.createElement('td');
    tdInt.className = 'num';
    tdInt.textContent = kroner(item.interest_amount);
    const tdTot = document.createElement('td');
    tdTot.className = 'num';
    tdTot.textContent = kroner(item.total_amount);
    tr.append(tdNo, tdBuyer, tdDue, tdDays, tdKind, tdFee, tdInt, tdTot);
    tbody.append(tr);
  }
}

/** Build one editable mass-invoice line row with decimal inputmode and VAT filtering. */
export function createMassLineRowElement(
  rawOptions: readonly { tax_code: string; label: string }[],
  vatRegistered: boolean,
  onRemove: (row: HTMLElement) => void,
): HTMLDivElement {
  const row = document.createElement('div');
  row.className = 'mass-line-row';

  const desc = document.createElement('input');
  desc.type = 'text';
  desc.placeholder = t(
    'Beskrivelse, f.eks. Årskontingent 2026',
    'Description, e.g. Annual membership fee 2026',
  );
  desc.setAttribute('aria-label', t('Beskrivelse', 'Description'));
  desc.dataset.field = 'description';
  desc.maxLength = 500;

  const qty = document.createElement('input');
  qty.type = 'text';
  qty.inputMode = 'decimal';
  qty.value = '1';
  qty.placeholder = t('Antall', 'Quantity');
  qty.setAttribute('aria-label', t('Antall', 'Quantity'));
  qty.dataset.field = 'quantity';

  const price = document.createElement('input');
  price.type = 'text';
  price.inputMode = 'decimal';
  price.placeholder = t('Pris eks. mva', 'Price excl. VAT');
  price.setAttribute('aria-label', t('Pris eks. mva', 'Price excl. VAT'));
  price.dataset.field = 'unit_price';

  const taxSelect = document.createElement('select');
  taxSelect.setAttribute('aria-label', t('Mva-kode', 'VAT code'));
  taxSelect.dataset.field = 'tax_code';
  const options = vatRegistered ? rawOptions : rawOptions.filter((opt) => opt.tax_code === '0');
  for (const opt of options) {
    const optionEl = document.createElement('option');
    optionEl.value = opt.tax_code;
    optionEl.textContent = `${opt.tax_code}: ${opt.label}`;
    if (!vatRegistered && opt.tax_code === '0') optionEl.selected = true;
    taxSelect.append(optionEl);
  }

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn btn-ghost btn-small';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.addEventListener('click', () => onRemove(row));

  row.append(desc, qty, price, taxSelect, removeBtn);
  return row;
}
