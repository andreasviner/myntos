/**
 * Pure presentation, validation, and filtering helpers for:
 * - Automatisk bokføring og leverandørregler (/autopost/)
 * - Handlingsforslag i KI-chat (/ki/)
 */

import type {
  AutopostAuditEntry,
  AutopostCodingSource,
  AutopostDecision,
  AutopostSourceKind,
  ChatActionProposal,
  ChatActionType,
  SupplierCodingRule,
} from './api_autopost';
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
  const num = Number(parsed);
  if (!Number.isFinite(num) || num <= 0) return null;
  return parsed;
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
  switch (resultKind) {
    case 'faktura_utkast':
      return t('Åpne fakturautkast', 'Open invoice draft');
    case 'kreditnota':
      return t('Åpne kreditnota', 'Open credit note');
    case 'tilbud_utkast':
      return t('Åpne tilbudsutkast', 'Open quote draft');
    case 'manuelt_bilag':
      return t('Åpne manuelt bilag', 'Open manual voucher');
    case 'kontantstrom':
      return t('Åpne bilag i kontantstrøm', 'Open payment voucher');
    case 'reversering':
      return t('Åpne reverseringsbilag', 'Open reversal voucher');
    case 'fast_faktura_forslag':
      return t('Åpne Faste fakturaer', 'Open Recurring invoices');
    case 'api_handling':
      return t('Åpne side', 'Open page');
    default:
      return t('Åpne opprettet dokument', 'Open created document');
  }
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
      const discount = Number(asString(line.discount_percent) || '0');
      const netVal =
        Number(qty) * Number(price) * (Number.isFinite(discount) && discount > 0 ? 1 - discount / 100 : 1);
      const detailParts = [
        `${formatDecimalDisplay(qty)} × ${kroner(price)}`,
        Number.isFinite(discount) && discount > 0 ? t(`${discount} % rabatt`, `${discount}% discount`) : '',
        t(`mva-kode ${tax}`, `VAT code ${tax}`),
      ].filter(Boolean);
      rows.push({
        label: desc,
        detail: detailParts.join(' · '),
        amount: kroner(String(netVal)),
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
      rows.push({
        label: desc,
        detail:
          price !== ''
            ? `${formatDecimalDisplay(qty)} × ${kroner(price)}`
            : t('Mangler pris eks. mva', 'Missing price excl. VAT'),
        amount:
          price !== ''
            ? kroner(String(Number(qty) * Number(price)))
            : t('Mangler pris', 'Missing price'),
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
