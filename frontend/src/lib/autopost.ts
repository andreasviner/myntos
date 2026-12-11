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
import { isoDate, kroner, orgnummer } from './format';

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
  const rawMax = input.maxAmountNok.trim().replace(/\s+/g, '').replace(',', '.');
  if (rawMax !== '') {
    const val = Number(rawMax);
    if (!Number.isFinite(val) || val <= 0) {
      return 'Maksbeløp på regelen må være større enn 0 kr.';
    }
  }
  return null;
}

/** Normalise a user-entered Norwegian decimal string (e.g. `"25 000,50"`) into `"25000.50"`. */
export function normaliseMoneyInput(raw: string): string | null {
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.');
  if (cleaned === '') return null;
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) return null;
  const num = Number(cleaned);
  if (!Number.isFinite(num) || num <= 0) return null;
  return cleaned;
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
      return 'Fakturautkast';
    case 'utkast_tilbud':
      return 'Tilbudsutkast';
    case 'utkast_manuelt_bilag':
      return 'Manuelt bilag';
    case 'utkast_kontantstrom':
      return 'Kontantstrøm-bilag';
    case 'reverser_bilag':
      return 'Reversering av bilag';
    case 'api_utfor':
      return 'Handling';
  }
}

export function actionConfirmButtonLabel(actionType: ChatActionType): string {
  if (actionType === 'utkast_faktura' || actionType === 'utkast_tilbud') {
    return 'Bekreft og opprett utkast';
  }
  if (actionType === 'reverser_bilag') {
    return 'Bekreft og reverser';
  }
  if (actionType === 'api_utfor') {
    return 'Godkjenn og utfør';
  }
  return 'Bekreft og bokfør';
}

export function actionOpenLinkLabel(resultKind: string | null): string {
  switch (resultKind) {
    case 'faktura_utkast':
      return 'Åpne fakturautkast';
    case 'tilbud_utkast':
      return 'Åpne tilbudsutkast';
    case 'manuelt_bilag':
      return 'Åpne manuelt bilag';
    case 'kontantstrom':
      return 'Åpne bilag i kontantstrøm';
    case 'reversering':
      return 'Åpne reverseringsbilag';
    case 'api_handling':
      return 'Åpne side';
    default:
      return 'Åpne opprettet dokument';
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

/** Build structured preview rows for a KI chat action card without trusting arbitrary fields. */
export function extractActionPreviewRows(proposal: ChatActionProposal): ActionPreviewRow[] {
  const payload = proposal.payload ?? {};
  const rows: ActionPreviewRow[] = [];

  if (proposal.action_type === 'utkast_faktura' || proposal.action_type === 'utkast_tilbud') {
    const buyer = asString(payload.buyer_name);
    if (buyer !== '') {
      rows.push({
        label: 'Kunde',
        detail:
          proposal.action_type === 'utkast_faktura'
            ? `Forfall om ${asString(payload.due_days || 14)} dager`
            : `Gyldig i ${asString(payload.valid_days || 30)} dager`,
        amount: buyer,
      });
    }
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const desc = asString(line.description) || 'Linje';
      const qty = asString(line.quantity) || '1';
      const price = asString(line.unit_price) || '0.00';
      const tax = asString(line.tax_code) || '3';
      rows.push({
        label: desc,
        detail: `${qty} × ${kroner(price)} · mva-kode ${tax}`,
        amount: kroner(String(Number(qty) * Number(price))),
      });
    }
    return rows;
  }

  if (proposal.action_type === 'utkast_manuelt_bilag') {
    const occurred = asString(payload.occurred_on);
    if (occurred !== '') {
      rows.push({
        label: 'Dato',
        detail: asString(payload.description),
        amount: isoDate(occurred),
      });
    }
    const lines = Array.isArray(payload.lines) ? payload.lines : [];
    for (const raw of lines) {
      if (typeof raw !== 'object' || raw === null) continue;
      const line = raw as Record<string, unknown>;
      const acc = asString(line.account_number);
      const debit = asString(line.debit) || '0.00';
      const credit = asString(line.credit) || '0.00';
      const isDebit = Number(debit) > 0;
      const tax = asString(line.tax_code);
      rows.push({
        label: `Konto ${acc}`,
        detail: [asString(line.description), tax !== '' ? `mva ${tax}` : '']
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
        label: 'Originalbilag',
        detail: [occurred !== '' ? isoDate(occurred) : '', desc].filter(Boolean).join(' · '),
        amount: voucherNo,
      });
    }
    const explanation = asString(payload.explanation);
    if (explanation !== '') {
      rows.push({
        label: 'Begrunnelse',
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
        label: `Konto ${acc}`,
        detail: [accDesc, tax !== '' ? `mva ${tax}` : ''].filter(Boolean).join(' · '),
        amount: isDebit ? `D ${kroner(debit)}` : `K ${kroner(credit)}`,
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
  const direction = asString(payload.direction) === 'inn' ? 'Innbetaling' : 'Utbetaling';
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
