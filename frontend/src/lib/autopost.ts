/**
 * Pure presentation, validation, and filtering helpers for:
 * - Automatisk bokføring og leverandørregler (/autopost/)
 * - Handlingsforslag i KI-chat (/ki/)
 */

import type {
  AutopostAuditEntry,
  AutopostCodingSource,
  AutopostDecision,
  AutopostPreviewItem,
  AutopostSourceKind,
  ChatActionProposal,
  ChatActionType,
  SupplierCodingRule,
} from './api_autopost';
import { formatOreBigInt, parseDecimalToOreBigInt } from './amount';
import { formatDecimalDisplay, isoDate, kroner, orgnummer } from './format';
import { t } from './i18n';
import { parseNorwegianAmount, parseNorwegianNumber } from './number_parse';

export interface PurchaseVatOption {
  code: string;
  label: string;
}

export const PURCHASE_VAT_OPTIONS: readonly PurchaseVatOption[] = [
  { code: '1', label: '1 · Inngående mva 25 %' },
  { code: '11', label: '11 · Inngående mva 15 % (næringsmidler)' },
  { code: '13', label: '13 · Inngående mva 12 % (transport/overnatting)' },
  { code: '0', label: '0 · Ingen mva / ikke fradragsberettiget' },
  { code: '81', label: '81 · Innførsel av varer 25 % (med fradrag)' },
  { code: '86', label: '86 · Tjenester fra utlandet 25 % (med fradrag)' },
];

/** Convert a backend decimal confidence string (e.g. `"0.920"`) into an integer percentage `0..100`. */
export function confidencePercent(raw: string): number {
  const num = Number(raw);
  if (!Number.isFinite(num)) return 0;
  return Math.max(0, Math.min(100, Math.round(num * 100)));
}

/** Convert a percentage `50..100` into a 3-decimal string accepted by the backend (`"0.920"`). */
export function percentToConfidenceDecimal(percent: number): string {
  const clamped = Math.max(50, Math.min(100, Math.round(percent)));
  return (clamped / 100).toFixed(3);
}

/** Norwegian label for an autopost audit decision. */
export function decisionLabel(decision: AutopostDecision): string {
  switch (decision) {
    case 'bokfort':
      return 'Bokført';
    case 'holdt_tilbake':
      return 'Holdt tilbake';
    case 'feilet':
      return 'Feilet';
  }
}

/** Norwegian label for how an invoice line was coded. */
export function codingSourceLabel(source: AutopostCodingSource | null): string {
  switch (source) {
    case 'regel':
      return 'Leverandørregel';
    case 'ki':
      return 'KI-forslag';
    case 'blandet':
      return 'Regel + KI';
    default:
      return 'Ikke kontert';
  }
}

/** Norwegian label for the incoming channel. */
export function sourceKindLabel(kind: AutopostSourceKind): string {
  return kind === 'ehf' ? 'EHF' : 'E-post';
}

/** Concise Norwegian description of what a supplier/line coding rule matches. */
export function ruleMatcherSummary(
  rule: Pick<SupplierCodingRule, 'supplier_orgnr' | 'supplier_name_contains' | 'line_keyword'>,
): string {
  const parts: string[] = [];
  if (rule.supplier_orgnr) parts.push(`Orgnr ${orgnummer(rule.supplier_orgnr)}`);
  if (rule.supplier_name_contains) parts.push(`Navn inneholder «${rule.supplier_name_contains}»`);
  if (rule.line_keyword) parts.push(`EHF-linje inneholder «${rule.line_keyword}»`);
  return parts.length > 0 ? parts.join(' · ') : 'Uten kriterium';
}

export interface RuleDraftInput {
  priority: string;
  supplierOrgnr: string;
  supplierNameContains: string;
  lineKeyword: string;
  accountNumber: string;
  taxCode: string;
  maxAmountNok: string;
}

/** Client-side pre-validation before saving a supplier or EHF line coding rule. */
export function validateRuleDraft(input: RuleDraftInput): string | null {
  const orgnr = input.supplierOrgnr.replace(/\s+/g, '');
  const name = input.supplierNameContains.trim();
  const kw = input.lineKeyword.trim();
  if (orgnr === '' && name === '' && kw === '') {
    return 'Oppgi minst organisasjonsnummer, del av leverandørnavn eller nøkkelord på EHF-linje.';
  }
  if (orgnr !== '' && !/^\d{9}$/.test(orgnr)) {
    return 'Organisasjonsnummer må bestå av nøyaktig 9 sifre.';
  }
  const prio = Number(input.priority);
  if (!Number.isInteger(prio) || prio < 1 || prio > 10000) {
    return 'Prioritet må være et heltall mellom 1 og 10 000.';
  }
  if (input.accountNumber.trim() === '') {
    return 'Velg eller skriv inn en gyldig kostnadskonto (f.eks. 6810).';
  }
  if (input.taxCode.trim() === '') {
    return 'Velg en mva-kode for kjøp.';
  }
  const rawMax = input.maxAmountNok.trim();
  if (rawMax !== '') {
    const val = parseNorwegianNumber(rawMax, { decimals: 2 });
    if (val === null || val <= 0) {
      return 'Maksbeløp på regelen må være større enn 0 kr.';
    }
  }
  return null;
}

/** Normalise a user-entered Norwegian decimal string (e.g. `"25 000,50"`) into `"25000.50"`. */
export function normaliseMoneyInput(raw: string): string | null {
  const parsed = parseNorwegianAmount(raw, { decimals: 2, emptyAsZero: false });
  if (parsed === null || parsed.startsWith('-')) return null;
  const ore = parseDecimalToOreBigInt(parsed, { emptyAsZero: false });
  if (ore === null || ore <= 0n) return null;
  return parsed;
}

/**
 * Compute a line's net amount string (`"1234.50"`) using exact BigInt scaled
 * arithmetic so invoice/quote chat previews never suffer float drift or `NaN`.
 */
export function computePreviewLineNet(
  qtyRaw: string,
  priceRaw: string,
  discountRaw = '0',
): string | null {
  const toScaled = (raw: string, scale: number): bigint | null => {
    const parsed = parseNorwegianAmount(raw, {
      decimals: scale,
      emptyAsZero: false,
      allowThousandsDot: false,
    });
    if (parsed === null) return null;
    const negative = parsed.startsWith('-');
    const unsigned = negative ? parsed.slice(1) : parsed;
    const [whole = '0', frac = ''] = unsigned.split('.');
    const padded = frac.padEnd(scale, '0').slice(0, scale);
    const mag = BigInt(whole || '0') * 10n ** BigInt(scale) + BigInt(padded || '0');
    return negative ? -mag : mag;
  };
  const qty = toScaled(qtyRaw, 4);
  const price = toScaled(priceRaw, 4);
  if (qty === null || price === null) return null;
  const disc = toScaled(discountRaw.trim() === '' ? '0' : discountRaw, 4);
  const factor = disc !== null && disc > 0n && disc <= 1_000_000n ? 1_000_000n - disc : 1_000_000n;
  // qty (1e4) * price (1e4) * factor (1e6) = 1e14; divide by 1e12 (half-up) -> integer øre (1e2).
  const scaled = qty * price * factor;
  const divisor = 1_000_000_000_000n;
  const half = divisor / 2n;
  const ore = scaled >= 0n ? (scaled + half) / divisor : -((-scaled + half) / divisor);
  return formatOreBigInt(ore);
}

export interface AuditFilterOptions {
  decision?: AutopostDecision | 'alle';
  sourceKind?: AutopostSourceKind | 'alle';
  search?: string;
}

/** Pure client-side filter for the automatic posting audit log. */
export function filterAuditEntries(
  entries: readonly AutopostAuditEntry[],
  options: AuditFilterOptions,
): AutopostAuditEntry[] {
  const term = (options.search ?? '').trim().toLocaleLowerCase('nb-NO');
  return entries.filter((entry) => {
    if (options.decision && options.decision !== 'alle' && entry.decision !== options.decision) {
      return false;
    }
    if (
      options.sourceKind &&
      options.sourceKind !== 'alle' &&
      entry.source_kind !== options.sourceKind
    ) {
      return false;
    }
    if (term !== '') {
      const hay = `${entry.supplier_name} ${entry.reason}`.toLocaleLowerCase('nb-NO');
      if (!hay.includes(term)) return false;
    }
    return true;
  });
}

// --- Helpers for actionable AI proposals inside /ki/ chat (#51) ----------------

export function actionTypeLabel(actionType: ChatActionType): string {
  switch (actionType) {
    case 'utkast_faktura':
      return t('Fakturautkast', 'Invoice draft');
    case 'utkast_tilbud':
      return t('Tilbudsutkast', 'Quote draft');
    case 'utkast_manuelt_bilag':
      return t('Manuelt bilag', 'Manual voucher');
    case 'utkast_kontantstrom':
      return t('Kontantstrøm-bilag', 'Cash-flow voucher');
    case 'reverser_bilag':
      return t('Reversering av bilag', 'Voucher reversal');
    case 'forhandsfyll_fast_faktura':
      return t('Fast faktura', 'Recurring invoice');
    case 'api_utfor':
      return t('Handling', 'Action');
  }
}

export function actionConfirmButtonLabel(actionType: ChatActionType): string {
  if (actionType === 'utkast_faktura' || actionType === 'utkast_tilbud') {
    return t('Bekreft og opprett utkast', 'Confirm and create draft');
  }
  if (actionType === 'reverser_bilag') {
    return t('Bekreft og reverser', 'Confirm and reverse');
  }
  if (actionType === 'forhandsfyll_fast_faktura') {
    return t('Åpne utfylt i Faste fakturaer →', 'Open prefilled in Recurring invoices →');
  }
  if (actionType === 'api_utfor') {
    return t('Godkjenn og utfør', 'Approve and execute');
  }
  return t('Bekreft og bokfør', 'Confirm and post');
}

export function actionOpenLinkLabel(resultKind: string | null): string {
  const labels: Record<string, [string, string]> = {
    faktura_utkast: ['Åpne fakturautkast', 'Open invoice draft'],
    kreditnota: ['Åpne kreditnota', 'Open credit note'],
    tilbud_utkast: ['Åpne tilbudsutkast', 'Open quote draft'],
    manuelt_bilag: ['Åpne manuelt bilag', 'Open manual voucher'],
    kontantstrom: ['Åpne bilag i kontantstrøm', 'Open payment voucher'],
    reversering: ['Åpne reverseringsbilag', 'Open reversal voucher'],
    fast_faktura_forslag: ['Åpne Faste fakturaer', 'Open Recurring invoices'],
    produkt: ['Åpne i Produkter', 'Open in Products'],
    kunde: ['Åpne i Kunder', 'Open in Customers'],
    leverandor: ['Åpne i Leverandører', 'Open in Suppliers'],
    prosjekt: ['Åpne i Timer og prosjekter', 'Open in Time & projects'],
    dimensjon: ['Åpne i Avdelinger', 'Open in Departments'],
    avtale: ['Åpne i Avtaler', 'Open in Agreements'],
    crm: ['Åpne i CRM', 'Open in CRM'],
    konto: ['Åpne i Kontoplan', 'Open in Chart of accounts'],
    api_handling: ['Åpne side', 'Open page'],
  };
  const hit = resultKind ? labels[resultKind] : undefined;
  return hit ? t(hit[0], hit[1]) : t('Åpne opprettet dokument', 'Open created document');
}

export interface ActionPreviewRow {
  label: string;
  detail: string;
  amount: string;
}

function asString(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);
  return '';
}

/**
 * Derive a short, calm plain-language direction hint for an NS 4102 manual
 * voucher line so flipped debit/credit proposals stand out at a glance.
 */
export function manualLineDirectionHint(accountNumber: string, isDebit: boolean): string {
  const digits = accountNumber.trim();
  if (!/^\d{4}/.test(digits)) return '';
  if (digits.startsWith('190')) {
    return isDebit ? t('Inn i kasse', 'Into cash') : t('Ut fra kasse', 'Out of cash');
  }
  if (digits.startsWith('19')) {
    return isDebit ? t('Inn på bank', 'Into bank') : t('Ut fra bank', 'Out of bank');
  }
  if (digits.startsWith('15')) {
    return isDebit
      ? t('Øker kundefordring', 'Increases receivable')
      : t('Reduserer kundefordring', 'Reduces receivable');
  }
  if (digits.startsWith('1')) {
    return isDebit ? t('Øker eiendel', 'Increases asset') : t('Reduserer eiendel', 'Reduces asset');
  }
  if (digits.startsWith('20')) {
    return isDebit
      ? t('Reduserer egenkapital', 'Reduces equity')
      : t('Øker egenkapital', 'Increases equity');
  }
  if (digits.startsWith('2')) {
    return isDebit
      ? t('Reduserer gjeld', 'Reduces liability')
      : t('Øker gjeld', 'Increases liability');
  }
  if (digits.startsWith('3')) {
    return isDebit
      ? t('Reduserer inntekt', 'Reduces revenue')
      : t('Øker inntekt', 'Increases revenue');
  }
  const first = digits[0];
  if (first === '4' || first === '5' || first === '6' || first === '7') {
    return isDebit
      ? t('Øker kostnad', 'Increases expense')
      : t('Reduserer kostnad', 'Reduces expense');
  }
  if (digits.startsWith('80')) {
    return isDebit
      ? t('Reduserer finansinntekt', 'Reduces finance income')
      : t('Øker finansinntekt', 'Increases finance income');
  }
  if (digits.startsWith('81')) {
    return isDebit
      ? t('Øker finanskostnad', 'Increases finance cost')
      : t('Reduserer finanskostnad', 'Reduces finance cost');
  }
  return '';
}

/** Build structured preview rows for a KI chat action card without trusting arbitrary fields. */
export function extractActionPreviewRows(proposal: ChatActionProposal): ActionPreviewRow[] {
  const payload = proposal.payload ?? {};
  const rows: ActionPreviewRow[] = [];

  if (proposal.action_type === 'utkast_faktura' || proposal.action_type === 'utkast_tilbud') {
    const buyer = asString(payload.buyer_name);
    const buyerOrgnr = asString(payload.buyer_orgnr);
    const addressParts = [
      asString(payload.buyer_address_line),
      [asString(payload.buyer_postal_code), asString(payload.buyer_city)].filter(Boolean).join(' '),
    ].filter(Boolean);
    const dueDate = asString(payload.due_date);
    const issueDate = asString(payload.issue_date);
    if (buyer !== '') {
      const buyerDetails: string[] = [];
      if (buyerOrgnr !== '') {
        buyerDetails.push(t(`Org.nr. ${orgnummer(buyerOrgnr)}`, `Org. no. ${orgnummer(buyerOrgnr)}`));
      }
      if (addressParts.length > 0) {
        buyerDetails.push(addressParts.join(', '));
      }
      if (proposal.action_type === 'utkast_faktura') {
        if (dueDate === '' && issueDate === '') {
          const days = asString(payload.due_days || 14);
          buyerDetails.push(t(`Forfall om ${days} dager`, `Due in ${days} days`));
        }
      } else {
        const validDays = asString(payload.valid_days || 30);
        buyerDetails.push(t(`Gyldig i ${validDays} dager`, `Valid for ${validDays} days`));
      }
      rows.push({
        label: t('Kunde', 'Customer'),
        detail: buyerDetails.join(' · '),
        amount: buyer,
      });
    }
    if (proposal.action_type === 'utkast_faktura') {
      if (issueDate !== '' || dueDate !== '') {
        const dateLabel =
          issueDate !== '' && dueDate !== ''
            ? t(`Fakturadato ${isoDate(issueDate)}`, `Invoice date ${isoDate(issueDate)}`)
            : issueDate !== ''
              ? t('Fakturadato', 'Invoice date')
              : t('Forfallsdato', 'Due date');
        rows.push({
          label: issueDate !== '' && dueDate !== '' ? t('Faktura og forfall', 'Dates') : dateLabel,
          detail: issueDate !== '' && dueDate !== '' ? dateLabel : '',
          amount:
            dueDate !== ''
              ? issueDate !== ''
                ? t(`Forfall ${isoDate(dueDate)}`, `Due ${isoDate(dueDate)}`)
                : isoDate(dueDate)
              : isoDate(issueDate),
        });
      }
      const deliveryDate = asString(payload.delivery_date);
      const deliveryPlace = asString(payload.delivery_place);
      if (deliveryDate !== '' || deliveryPlace !== '') {
        rows.push({
          label: t('Levering', 'Delivery'),
          detail: deliveryPlace,
          amount: deliveryDate !== '' ? isoDate(deliveryDate) : deliveryPlace,
        });
      }
      const buyerRef = asString(payload.buyer_reference);
      const orderRef = asString(payload.order_reference);
      if (buyerRef !== '' || orderRef !== '') {
        rows.push({
          label: t('Referanse', 'Reference'),
          detail: [
            buyerRef !== '' ? t(`Deres ref.: ${buyerRef}`, `Your ref.: ${buyerRef}`) : '',
            orderRef !== '' ? t(`PO: ${orderRef}`, `PO: ${orderRef}`) : '',
          ]
            .filter(Boolean)
            .join(' · '),
          amount: '',
        });
      }
      const bankAccount = asString(payload.bank_account);
      if (bankAccount !== '') {
        rows.push({
          label: t('Betales til', 'Pay to'),
          detail: '',
          amount: bankAccount,
        });
      }
      const note = asString(payload.note);
      if (note !== '') {
        rows.push({
          label: t('Merknad', 'Note'),
          detail: note,
          amount: '',
        });
      }
    }
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const desc = asString(line.description) || t('Linje', 'Line');
      const qty = asString(line.quantity) || '1';
      const price = asString(line.unit_price) || '0.00';
      const tax = asString(line.tax_code) || '3';
      const discountRaw = asString(line.discount_percent) || '0';
      const discount =
        parseNorwegianNumber(discountRaw, { decimals: 4, allowThousandsDot: false }) ?? 0;
      const netStr = computePreviewLineNet(qty, price, discountRaw);
      const detailParts = [
        `${formatDecimalDisplay(qty)} × ${kroner(price)}`,
        discount > 0 ? t(`${discount} % rabatt`, `${discount}% discount`) : '',
        t(`mva-kode ${tax}`, `VAT code ${tax}`),
      ].filter(Boolean);
      rows.push({
        label: desc,
        detail: detailParts.join(' · '),
        amount: netStr !== null ? kroner(netStr) : '',
      });
    }
    return rows;
  }

  if (proposal.action_type === 'utkast_manuelt_bilag') {
    const occurred = asString(payload.occurred_on);
    if (occurred !== '') {
      rows.push({
        label: t('Dato', 'Date'),
        detail: asString(payload.description),
        amount: isoDate(occurred),
      });
    }
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const acc = asString(line.account_number);
      const accDesc = asString(line.account_description);
      const debit = asString(line.debit) || '0.00';
      const credit = asString(line.credit) || '0.00';
      const isDebit = Number(debit) > 0;
      const tax = asString(line.tax_code);
      const directionHint = manualLineDirectionHint(acc, isDebit);
      rows.push({
        label: accDesc !== '' ? `${acc} ${accDesc}` : t(`Konto ${acc}`, `Account ${acc}`),
        detail: [
          directionHint,
          asString(line.description),
          tax !== '' ? t(`mva ${tax}`, `VAT ${tax}`) : '',
        ]
          .filter(Boolean)
          .join(' · '),
        amount: isDebit ? `D ${kroner(debit)}` : `K ${kroner(credit)}`,
      });
    }
    return rows;
  }

  if (proposal.action_type === 'reverser_bilag') {
    const voucherNo = asString(payload.voucher_number);
    const occurred = asString(payload.occurred_on);
    const desc = asString(payload.description);
    if (voucherNo !== '' || desc !== '') {
      rows.push({
        label: t('Originalbilag', 'Original voucher'),
        detail: [occurred !== '' ? isoDate(occurred) : '', desc].filter(Boolean).join(' · '),
        amount: voucherNo,
      });
    }
    const explanation = asString(payload.explanation);
    if (explanation !== '') {
      rows.push({
        label: t('Begrunnelse', 'Reason'),
        detail: explanation,
        amount: '',
      });
    }
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const acc = asString(line.account_number);
      const accDesc = asString(line.account_description);
      const debit = asString(line.debit) || '0.00';
      const credit = asString(line.credit) || '0.00';
      const isDebit = Number(debit) > 0;
      const tax = asString(line.tax_code);
      rows.push({
        label: t(`Konto ${acc}`, `Account ${acc}`),
        detail: [accDesc, tax !== '' ? t(`mva ${tax}`, `VAT ${tax}`) : ''].filter(Boolean).join(' · '),
        amount: isDebit ? `D ${kroner(debit)}` : `K ${kroner(credit)}`,
      });
    }
    return rows;
  }

  if (proposal.action_type === 'forhandsfyll_fast_faktura') {
    const intervalMap: Record<string, string> = {
      maanedlig: t('Månedlig', 'Monthly'),
      kvartalsvis: t('Kvartalsvis', 'Quarterly'),
      halvaarlig: t('Halvårlig', 'Semi-annually'),
      aarlig: t('Årlig', 'Annually'),
    };
    const intervalVal = asString(payload.interval);
    const nextDate = asString(payload.next_issue_date);
    const mode = asString(payload.automation_mode);
    const modeText =
      mode === 'auto_send'
        ? t('Send automatisk', 'Send automatically')
        : mode === 'auto_utkast'
          ? t('Godkjenn først', 'Approve first')
          : t('Ikke oppgitt', 'Not specified');
    rows.push({
      label: t('Plan', 'Schedule'),
      detail: [
        intervalVal ? (intervalMap[intervalVal] ?? intervalVal) : t('Mangler intervall', 'Missing interval'),
        nextDate
          ? t(`Neste ${isoDate(nextDate)}`, `Next ${isoDate(nextDate)}`)
          : t('Mangler startdato', 'Missing start date'),
      ].join(' · '),
      amount: modeText,
    });
    const customers = Array.isArray(payload.customers) ? payload.customers : [];
    const custNames = customers
      .map((item) => (typeof item === 'object' && item !== null ? asString((item as Record<string, unknown>).name) : ''))
      .filter(Boolean);
    rows.push({
      label: t('Kunder', 'Customers'),
      detail: custNames.length > 0 ? custNames.join(', ') : t('Mangler kunde', 'Missing customer'),
      amount:
        custNames.length > 0
          ? t(`${custNames.length} stk`, `${custNames.length} selected`)
          : t('Mangler', 'Missing'),
    });
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const desc = asString(line.description) || t('Mangler beskrivelse', 'Missing description');
      const qty = asString(line.quantity) || '1';
      const price = asString(line.unit_price);
      const netStr = price !== '' ? computePreviewLineNet(qty, price) : null;
      rows.push({
        label: desc,
        detail:
          price !== ''
            ? `${formatDecimalDisplay(qty)} × ${kroner(price)}`
            : t('Mangler pris eks. mva', 'Missing price excl. VAT'),
        amount:
          netStr !== null ? kroner(netStr) : t('Mangler pris', 'Missing price'),
      });
    }
    return rows;
  }

  if (proposal.action_type === 'api_utfor') {
    const rawRows = Array.isArray(payload.summary_rows) ? payload.summary_rows : [];
    for (const raw of rawRows) {
      if (typeof raw !== 'object' || raw === null) continue;
      const item = raw as Record<string, unknown>;
      const label = asString(item.label);
      const detail = asString(item.detail);
      const value = asString(item.value);
      if (label === '' && value === '') continue;
      rows.push({
        label: label || detail,
        detail: label !== '' ? detail : '',
        amount: value,
      });
    }
    return rows;
  }

  // utkast_kontantstrom
  const occurred = asString(payload.occurred_on);
  const typeCode = asString(payload.type_code);
  const direction =
    asString(payload.direction) === 'inn'
      ? t('Innbetaling', 'Incoming payment')
      : t('Utbetaling', 'Outgoing payment');
  const gross = asString(payload.gross_amount) || '0.00';
  rows.push({
    label: `${direction} (${typeCode})`,
    detail: occurred !== '' ? `${isoDate(occurred)} · ${asString(payload.description)}` : asString(payload.description),
    amount: kroner(gross),
  });
  return rows;
}

/**
 * Parse a KI chat or deep-link action hash such as `#bilag-5365`, `#utkast-12`,
 * `#faktura-42`, or `#tilbud-4` into its positive integer record id, or `null`
 * for any other hash.
 */
export function parseActionHashId(
  hash: string,
  prefix: 'bilag' | 'utkast' | 'tilbud' | 'faktura',
): number | null {
  const cleaned = hash.startsWith('#') ? hash.slice(1) : hash;
  const match = new RegExp(`^${prefix}-([1-9]\\d*)$`).exec(cleaned.trim());
  if (match === null) return null;
  const parsed = Number(match[1]);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

// --- /autopost/ page helpers & table row builders -----------------------------

export function formatAutopostTimestamp(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return new Intl.DateTimeFormat('nb-NO', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Europe/Oslo',
  }).format(dt);
}

/**
 * Ensure `value` exists as an `<option>` on `select` before setting `select.value`.
 * Prevents silently blanking a non-standard VAT code or deactivated dimension
 * when opening an existing supplier rule for editing.
 */
export function ensureSelectOption(
  select: HTMLSelectElement,
  value: string,
  label: string,
): void {
  if (value === '') {
    select.value = '';
    return;
  }
  const hasOption = [...select.options].some((opt) => opt.value === value);
  if (!hasOption) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    opt.dataset.dynamicOption = 'true';
    select.append(opt);
  }
  select.value = value;
}

/** Remove any temporary preserved options inserted by {@link ensureSelectOption}. */
export function clearDynamicSelectOptions(select: HTMLSelectElement): void {
  for (const opt of [...select.querySelectorAll<HTMLOptionElement>('option[data-dynamic-option="true"]')]) {
    opt.remove();
  }
}

function elText<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text: string,
  className?: string,
  noTranslate = false,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  if (noTranslate) node.dataset.noTranslate = '';
  return node;
}

function tdWith(...children: (Node | string)[]): HTMLTableCellElement {
  const td = document.createElement('td');
  td.append(...children);
  return td;
}

/** Render one preview table row on `/autopost/`. */
export function buildAutopostPreviewRow(
  item: AutopostPreviewItem,
  dimensionLabels: ReadonlyMap<number, string>,
): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const metaBits = [
    item.invoice_number ? `Faktura ${item.invoice_number}` : '',
    item.invoice_date ? isoDate(item.invoice_date) : '',
    item.supplier_orgnr ? `orgnr ${orgnummer(item.supplier_orgnr)}` : '',
  ].filter(Boolean);

  const lineUl = document.createElement('ul');
  lineUl.className = 'line-list';
  for (const ln of item.lines) {
    const li = document.createElement('li');
    li.className = 'line-item';
    const accTxt = ln.account_number
      ? `Konto ${ln.account_number} · mva ${ln.tax_code ?? '0'}`
      : 'Ikke kontert';
    const dimTxt =
      ln.dimension_value_id !== null
        ? ` · ${dimensionLabels.get(ln.dimension_value_id) ?? `Dim #${ln.dimension_value_id}`}`
        : '';
    li.append(
      elText('strong', `${accTxt}${dimTxt}`),
      elText('span', `${ln.description} (${kroner(ln.gross_amount)})`, 'sub-meta'),
    );
    lineUl.append(li);
  }

  const tdDecision = document.createElement('td');
  if (item.eligible) {
    tdDecision.append(elText('span', t('Klar til bokføring', 'Ready to book'), 'pill-ok'));
  } else {
    tdDecision.append(elText('span', t('Holdes tilbake', 'Held back'), 'pill-hold'));
    if (item.hold_reasons.length > 0) {
      const ul = document.createElement('ul');
      ul.className = 'hold-list';
      for (const reason of item.hold_reasons) ul.append(elText('li', reason));
      tdDecision.append(ul);
    }
  }

  tr.append(
    tdWith(elText('span', sourceKindLabel(item.source_kind), 'pill-muted')),
    tdWith(
      elText('strong', item.supplier_name, undefined, true),
      elText(
        'span',
        metaBits.join(' · ') || t(`Dokument #${item.source_id}`, `Document #${item.source_id}`),
        'sub-meta',
      ),
    ),
    elText(
      'td',
      item.currency === 'NOK'
        ? kroner(item.amount_nok)
        : t(`${item.currency} (manuell)`, `${item.currency} (manual)`),
      'num',
    ),
    tdWith(lineUl),
    tdWith(
      elText('strong', `${confidencePercent(item.confidence)} %`),
      elText('span', codingSourceLabel(item.coding_source), 'sub-meta'),
    ),
    tdDecision,
  );
  return tr;
}

/** Render one audit-log table row on `/autopost/`. */
export function buildAutopostAuditRow(entry: AutopostAuditEntry): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const pillClass =
    entry.decision === 'bokfort'
      ? 'pill-ok'
      : entry.decision === 'holdt_tilbake'
        ? 'pill-hold'
        : 'pill-fail';
  const tdReason = tdWith(elText('span', entry.reason || '–'));
  if (entry.supplier_invoice_id !== null || entry.transaction_pk !== null) {
    const link = document.createElement('a');
    link.className = 'audit-link';
    link.href =
      entry.supplier_invoice_id !== null
        ? `/leverandorfaktura/#faktura-${entry.supplier_invoice_id}`
        : `/kontantstrom/#bilag-${entry.transaction_pk}`;
    link.textContent =
      entry.supplier_invoice_id !== null
        ? t('Åpne leverandørfaktura →', 'Open supplier invoice →')
        : t('Åpne bilag →', 'Open voucher →');
    tdReason.append(document.createElement('br'), link);
  }
  tr.append(
    elText('td', formatAutopostTimestamp(entry.created_at)),
    tdWith(elText('span', sourceKindLabel(entry.source_kind), 'pill-muted')),
    elText('td', entry.supplier_name, undefined, true),
    elText('td', kroner(entry.amount_nok), 'num'),
    tdWith(elText('span', decisionLabel(entry.decision), pillClass)),
    elText('td', `${confidencePercent(entry.confidence)} % (${codingSourceLabel(entry.coding_source)})`),
    tdReason,
  );
  return tr;
}
