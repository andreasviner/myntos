/**
 * Pure payload conversion and per-company cached metadata loader for inline
 * KI invoice cards mounted on `/` (front page) and `/ki/` (AI chat).
 */
import {
  getFakturaCatalogue,
  getNextFakturaNumber,
  getPeppol,
  listParties,
  type Company,
  type DraftedLine,
  type Faktura,
  type FakturaCatalogue,
  type FakturaDraft,
  type FakturaPayload,
  type InvoiceLanguage,
  type InvoiceLine,
  type NextNumber,
  type Party,
  type PeppolStanding,
  type RegisterBuyerSuggestion,
  type RegisteredUnit,
} from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { invoiceEligibleBankAccounts } from '../bank_account_kinds';
import { todayIso } from '../format';
import { isVatActiveOn } from '../oppgjor';
import { parseScaledBigInt } from './decimal_math';
import { EXEMPT_SALES_ACCOUNT, NO_VAT_CODE, addIsoDays, isExemptSalesAccount } from './labels';

export interface InlineInvoiceEnv {
  companyId: number;
  catalogue: FakturaCatalogue;
  parties: Party[];
  peppol: PeppolStanding | null;
  nextNumber: NextNumber | null;
}

const envCache = new Map<number, Promise<InlineInvoiceEnv>>();

/**
 * Load catalogue, customer list, Peppol standing, and next-number preview for
 * `companyId`, cached per company for this page load to avoid redundant API
 * calls across multiple chat cards or multi-turn edits.
 */
export function loadInlineInvoiceEnv(
  companyId: number,
  options: { force?: boolean } = {},
): Promise<InlineInvoiceEnv> {
  if (!options.force) {
    const existing = envCache.get(companyId);
    if (existing !== undefined) return existing;
  }
  const promise = Promise.all([
    getFakturaCatalogue(),
    listParties(companyId).catch(() => [] as Party[]),
    getPeppol(companyId).catch(() => null),
    getNextFakturaNumber(companyId).catch(() => null),
  ])
    .then(([catalogue, allParties, peppol, nextNumber]) => ({
      companyId,
      catalogue,
      parties: allParties.filter((p) => p.party_type === 'kunde'),
      peppol,
      nextNumber,
    }))
    .catch((err) => {
      envCache.delete(companyId);
      throw err;
    });
  envCache.set(companyId, promise);
  return promise;
}

export function invalidateInlineInvoiceEnv(companyId?: number): void {
  if (companyId === undefined) {
    envCache.clear();
  } else {
    envCache.delete(companyId);
  }
}

/** Whether a parsed `FakturaDraft` has enough data (buyer + >=1 line) to save as a draft. */
export function canSaveInlineDraft(proposal: FakturaDraft): boolean {
  const hasBuyer =
    proposal.party_id !== null ||
    (proposal.buyer_name !== null && proposal.buyer_name.trim() !== '');
  return hasBuyer && proposal.lines.length > 0;
}

function normalizeLineDescKey(raw: string): string {
  return raw.trim().replace(/\s+/g, ' ').toLocaleLowerCase('nb');
}

function findMatchingExistingLine(
  line: DraftedLine,
  index: number,
  totalLines: number,
  existingLines: readonly InvoiceLine[] | undefined,
): InvoiceLine | undefined {
  if (!existingLines || existingLines.length === 0) return undefined;
  const descKey = normalizeLineDescKey(line.description);
  const atIndex = existingLines[index];
  if (atIndex !== undefined && normalizeLineDescKey(atIndex.description) === descKey) {
    return atIndex;
  }
  const byDesc = existingLines.filter((item) => normalizeLineDescKey(item.description) === descKey);
  if (byDesc.length === 1) {
    return byDesc[0];
  }
  if (existingLines.length === totalLines && atIndex !== undefined) {
    return atIndex;
  }
  return undefined;
}

function resolveLineDiscountPercent(
  line: DraftedLine,
  index: number,
  totalLines: number,
  existingLines: readonly InvoiceLine[] | undefined,
): string {
  if (
    line.discount_percent !== undefined &&
    line.discount_percent !== null &&
    line.discount_percent.trim() !== ''
  ) {
    return line.discount_percent.trim();
  }
  const matched = findMatchingExistingLine(line, index, totalLines, existingLines);
  return matched?.discount_percent || '0';
}

function resolveLineIncomeAccount(
  line: DraftedLine,
  index: number,
  totalLines: number,
  existingLines: readonly InvoiceLine[] | undefined,
): string | null {
  if (
    line.income_account_number !== undefined &&
    line.income_account_number !== null &&
    line.income_account_number.trim() !== ''
  ) {
    return line.income_account_number.trim();
  }
  const matched = findMatchingExistingLine(line, index, totalLines, existingLines);
  const existingAccount = matched?.income_account_number?.trim();
  return existingAccount ? existingAccount : null;
}

function isPositiveDecimalString(value: string | null | undefined): boolean {
  const scaled = parseScaledBigInt(value, 6, { allowThousandsDot: false });
  return scaled !== null && scaled > 0n;
}

/**
 * Build a `FakturaPayload` suitable for `POST /faktura` or `PATCH /faktura/{id}`
 * from a grounded `FakturaDraft`, applying sensible company defaults (today's
 * delivery date, company city, default payment terms, OCR auto-KID, and optional
 * Enhetsregisteret address lookup) without guessing any business terms.
 *
 * When `existingDraft` is provided (multi-turn revision via `edit_draft_id`),
 * preserves each line's `discount_percent` and the document-level discount
 * (`document_discount_percent` / `document_discount_amount`) unless the
 * proposal explicitly supplies replacement values.
 */
export function buildFakturaPayloadFromDraft(
  proposal: FakturaDraft,
  options: {
    company: Company;
    catalogue: FakturaCatalogue;
    parties: readonly Party[];
    registeredUnit?: RegisteredUnit | null;
    existingDraft?: Faktura | null;
    today?: string;
  },
): FakturaPayload {
  const today = options.today ?? todayIso();
  const deliveryDate = proposal.delivery_date ?? today;
  const dueDate =
    proposal.due_date ?? addIsoDays(today, options.catalogue.default_payment_term_days);
  const deliveryPlace =
    proposal.delivery_place?.trim() || options.company.city?.trim() || null;

  const matchedParty =
    proposal.party_id !== null
      ? options.parties.find((party) => party.id === proposal.party_id)
      : undefined;

  const unit = options.registeredUnit ?? null;
  const hasTextAddress = Boolean(
    proposal.buyer_address_line?.trim() ||
      proposal.buyer_postal_code?.trim() ||
      proposal.buyer_city?.trim(),
  );
  const buyerAddressLine = hasTextAddress
    ? proposal.buyer_address_line
    : (unit?.address_line ?? proposal.buyer_address_line);
  const buyerPostalCode = hasTextAddress
    ? proposal.buyer_postal_code
    : (unit?.postal_code ?? proposal.buyer_postal_code);
  const buyerCity = hasTextAddress
    ? proposal.buyer_city
    : (unit?.city ?? proposal.buyer_city);
  const buyerCountry = (unit?.country || 'NO').trim().toUpperCase();
  const effectiveBuyerCountry = (matchedParty?.country || buyerCountry || 'NO').trim().toUpperCase();

  const buyerIsBusiness =
    matchedParty !== undefined
      ? matchedParty.orgnr !== null
      : proposal.buyer_is_business !== null
        ? proposal.buyer_is_business
        : Boolean(proposal.buyer_orgnr);

  const eligibleAccounts = invoiceEligibleBankAccounts(options.company.bank_accounts);
  const primaryBank =
    eligibleAccounts.find((a) => a.is_primary) ?? eligibleAccounts[0] ?? null;

  const currency = (proposal.currency_code ?? 'NOK').toUpperCase();
  const language: InvoiceLanguage = proposal.language === 'en' ? 'en' : 'nb';
  const vatActive = isVatActiveOn(options.company, deliveryDate);
  const sellerIsBusiness = options.company.orgnr !== null;

  const existingLines = options.existingDraft?.lines;
  const lines = proposal.lines.map((line, index) => {
    let incomeAccount = resolveLineIncomeAccount(
      line,
      index,
      proposal.lines.length,
      existingLines,
    );
    let taxCode = line.tax_code;
    if (!vatActive) {
      taxCode = NO_VAT_CODE;
      if (sellerIsBusiness && (line.tax_code === '6' || isExemptSalesAccount(incomeAccount))) {
        incomeAccount = isExemptSalesAccount(incomeAccount) ? incomeAccount : EXEMPT_SALES_ACCOUNT;
      }
    }
    return {
      description: line.description,
      quantity: line.quantity,
      unit_code: line.unit_code || options.catalogue.default_unit || 'EA',
      unit_price: line.unit_price,
      tax_code: taxCode,
      discount_percent: resolveLineDiscountPercent(line, index, proposal.lines.length, existingLines),
      ...(incomeAccount !== null ? { income_account_number: incomeAccount } : {}),
    };
  });

  const buyerFields: Partial<FakturaPayload> =
    matchedParty !== undefined
      ? {
          party_id: matchedParty.id,
          buyer_is_business: matchedParty.orgnr !== null,
        }
      : {
          party_id: null,
          buyer_name: proposal.buyer_name?.trim() || unit?.name || '',
          buyer_orgnr: proposal.buyer_orgnr ?? unit?.orgnr ?? null,
          buyer_address_line: buyerAddressLine ?? null,
          buyer_postal_code: buyerPostalCode ?? null,
          buyer_city: buyerCity ?? null,
          buyer_country: buyerCountry,
          buyer_is_business: buyerIsBusiness,
        };

  const isEdit = proposal.edit_draft_id !== null && proposal.edit_draft_id !== undefined;
  const proposalHasPct = isPositiveDecimalString(proposal.document_discount_percent);
  const proposalHasAmt = isPositiveDecimalString(proposal.document_discount_amount);
  const docDiscountPercent =
    proposal.document_discount_percent !== undefined && proposal.document_discount_percent !== null
      ? proposal.document_discount_percent
      : proposalHasAmt
        ? '0'
        : options.existingDraft?.document_discount_percent;
  const docDiscountAmount =
    proposal.document_discount_amount !== undefined && proposal.document_discount_amount !== null
      ? proposal.document_discount_amount
      : proposalHasPct
        ? '0'
        : options.existingDraft?.document_discount_amount;

  return {
    ...buyerFields,
    delivery_date: deliveryDate,
    delivery_place: deliveryPlace,
    due_date: dueDate,
    currency_code: currency,
    language,
    buyer_reference: proposal.buyer_reference ?? (isEdit ? '' : null),
    order_reference: proposal.order_reference ?? (isEdit ? '' : null),
    note: proposal.note ?? (isEdit ? '' : null),
    payment_reference_auto:
      currency === 'NOK' &&
      effectiveBuyerCountry === 'NO' &&
      Boolean(primaryBank?.ocr_enabled),
    ...(primaryBank !== null ? { bank_account_id: primaryBank.id } : {}),
    ...(docDiscountPercent !== undefined && docDiscountPercent !== null
      ? { document_discount_percent: docDiscountPercent }
      : {}),
    ...(docDiscountAmount !== undefined && docDiscountAmount !== null
      ? { document_discount_amount: docDiscountAmount }
      : {}),
    lines,
  };
}

/** Extract a typed `RegisterBuyerSuggestion` from an `utkast_faktura` chat action payload, if any. */
export function extractBuyerSuggestionFromAction(
  proposal: ChatActionProposal,
): RegisterBuyerSuggestion | null {
  const raw = proposal.payload.buyer_register_suggestion;
  if (typeof raw !== 'object' || raw === null) return null;
  const rec = raw as Record<string, unknown>;
  if (typeof rec.orgnr !== 'string' || typeof rec.name !== 'string') return null;
  return {
    orgnr: rec.orgnr,
    name: rec.name,
    organisation_form: typeof rec.organisation_form === 'string' ? rec.organisation_form : null,
    organisation_form_description:
      typeof rec.organisation_form_description === 'string'
        ? rec.organisation_form_description
        : null,
    address_line: typeof rec.address_line === 'string' ? rec.address_line : null,
    postal_code: typeof rec.postal_code === 'string' ? rec.postal_code : null,
    city: typeof rec.city === 'string' ? rec.city : null,
    country: typeof rec.country === 'string' ? rec.country : null,
    bankrupt: Boolean(rec.bankrupt),
    under_liquidation: Boolean(rec.under_liquidation),
  };
}
