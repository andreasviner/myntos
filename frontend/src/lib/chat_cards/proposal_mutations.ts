/**
 * Quick-edit payload mutation helpers and `/faktura/` + `/tilbud/` manual
 * handoff builders for KI chat action proposals (`utkast_faktura`,
 * `utkast_tilbud`, `produkt`).
 */

import type { FakturaDraft, TilbudPrefill } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { counterpartyInitials } from '../compact_card';
import { decimalSign } from '../faktura/labels';
import { formatDecimalDisplay, isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { buildFakturaDraftPrefillHandoff, type KiHandoff } from '../kirouter';
import { parseNorwegianAmount } from '../number_parse';
import {
  extractPreviewCard,
  type CompactPreviewCard,
  type CompactPreviewLine,
  type CompactPreviewRow,
} from './preview_card_types';
import {
  calculateDocumentTotals,
  calculateProductPrices,
  formatNormalizedUnitPrice,
  formatProposalAmount,
  isProposalExecuting,
  isValidIsoCalendarDate,
  markProposalLocallyEdited,
  proposalCurrencyCode,
  readDueDays,
  readValidDays,
  strVal,
  type EditableLineDraft,
} from './proposal_math';

export interface EditValidationResult {
  ok: boolean;
  error?: string;
}

function normalizeEditableLines(
  inputs: readonly EditableLineDraft[],
  existingRawLines: readonly unknown[],
  mode: 'faktura' | 'tilbud',
  defaultTaxCode = '0',
): { ok: true; lines: Record<string, unknown>[] } | { ok: false; error: string } {
  if (inputs.length === 0) {
    return { ok: false, error: t('Legg til minst en linje.', 'Add at least one line.') };
  }
  const normalized: Record<string, unknown>[] = [];
  for (let i = 0; i < inputs.length; i += 1) {
    const row = inputs[i]!;
    const prevRaw =
      row.sourceIndex === null
        ? undefined
        : existingRawLines[row.sourceIndex !== undefined ? row.sourceIndex : i];
    const prev =
      typeof prevRaw === 'object' && prevRaw !== null
        ? ({ ...(prevRaw as Record<string, unknown>) } as Record<string, unknown>)
        : {};
    const desc = row.description.trim();
    if (desc === '') {
      return {
        ok: false,
        error: t(
          `Linje ${i + 1} må ha en beskrivelse.`,
          `Line ${i + 1} must have a description.`,
        ),
      };
    }
    const qty = parseNorwegianAmount(row.quantity, {
      decimals: 4,
      emptyAsZero: false,
      allowThousandsDot: false,
    });
    if (qty === null || qty.startsWith('-') || decimalSign(qty) <= 0) {
      return {
        ok: false,
        error: t(
          `Linje ${i + 1} må ha et gyldig antall større enn 0.`,
          `Line ${i + 1} must have a valid quantity greater than 0.`,
        ),
      };
    }
    const price = parseNorwegianAmount(row.unit_price, { decimals: 4, emptyAsZero: false });
    if (price === null || price.startsWith('-')) {
      return {
        ok: false,
        error: t(
          `Linje ${i + 1} må ha en gyldig enhetspris.`,
          `Line ${i + 1} must have a valid unit price.`,
        ),
      };
    }
    const taxCode = row.tax_code.trim() || defaultTaxCode;
    const next: Record<string, unknown> = {
      ...prev,
      description: desc,
      quantity: qty,
      unit_price: formatNormalizedUnitPrice(price),
      tax_code: taxCode,
    };
    if (mode === 'faktura') {
      if (!strVal(next.unit_code)) next.unit_code = row.unit_code || 'EA';
    } else if (!strVal(next.unit)) {
      next.unit = row.unit || 'stk';
    }
    normalized.push(next);
  }
  return { ok: true, lines: normalized };
}

function clearStaleBuyerIdentity(payload: Record<string, unknown>): void {
  delete payload.party_id;
  delete payload.buyer_register_suggestion;
  delete payload.buyer_orgnr;
  delete payload.buyer_orgnr_source;
  delete payload.buyer_address_line;
  delete payload.buyer_postal_code;
  delete payload.buyer_city;
  delete payload.buyer_country;
  delete payload.buyer_is_business;
  delete payload.invoice_email;
}

export interface InvoiceQuickEditInput {
  buyerName: string;
  dueDays: string;
  note: string;
  lines: EditableLineDraft[];
  defaultTaxCode?: string;
}

export function applyInvoiceQuickEdit(
  proposal: ChatActionProposal,
  input: InvoiceQuickEditInput,
): EditValidationResult {
  if (proposal.executed || isProposalExecuting(proposal)) {
    return {
      ok: false,
      error: t('Forslaget er allerede utført.', 'The proposal has already been executed.'),
    };
  }
  const buyerName = input.buyerName.trim();
  if (buyerName === '') {
    return { ok: false, error: t('Oppgi kundenavn.', 'Enter a customer name.') };
  }
  const dueRaw = input.dueDays.trim() || '14';
  if (!/^\d+$/.test(dueRaw)) {
    return {
      ok: false,
      error: t('Forfallsdager må være mellom 0 og 365.', 'Due days must be between 0 and 365.'),
    };
  }
  const parsedDueDays = Number.parseInt(dueRaw, 10);
  if (!Number.isInteger(parsedDueDays) || parsedDueDays < 0 || parsedDueDays > 365) {
    return {
      ok: false,
      error: t('Forfallsdager må være mellom 0 og 365.', 'Due days must be between 0 and 365.'),
    };
  }
  const defaultTaxCode = input.defaultTaxCode ?? '0';
  const payload = proposal.payload ?? {};
  const existingLines = Array.isArray(payload.lines) ? payload.lines : [];
  const lineCheck = normalizeEditableLines(input.lines, existingLines, 'faktura', defaultTaxCode);
  if (!lineCheck.ok) return lineCheck;

  const oldBuyer = strVal(payload.buyer_name);
  const oldDueDays = readDueDays(payload.due_days, 14);
  if (oldBuyer !== '' && oldBuyer.toLowerCase() !== buyerName.toLowerCase()) {
    clearStaleBuyerIdentity(payload);
  }
  payload.buyer_name = buyerName;
  payload.due_days = parsedDueDays;
  if (parsedDueDays !== oldDueDays) {
    delete payload.due_date;
  }
  const noteTrimmed = input.note.trim();
  payload.note = noteTrimmed !== '' ? noteTrimmed : null;
  payload.lines = lineCheck.lines;

  const totals = calculateDocumentTotals(lineCheck.lines, { defaultTaxCode });
  const currency = proposalCurrencyCode(proposal);
  const existingPreview =
    typeof payload.preview === 'object' && payload.preview !== null
      ? (payload.preview as Record<string, unknown>)
      : {};
  payload.preview = {
    ...existingPreview,
    total_eks_mva: totals.totalEksMva,
    total_mva: totals.totalMva,
    total_inkl_mva: totals.totalInklMva,
  };
  const existingCard = extractPreviewCard(proposal);
  if (existingCard !== null) {
    const compactLines: CompactPreviewLine[] = totals.lines.map((ln) => {
      const qtyLabel = `${formatDecimalDisplay(ln.quantity)} ${ln.unitLabel}`;
      const priceLabel = formatProposalAmount(ln.unitPrice, currency);
      const bits = [t(`${qtyLabel} à ${priceLabel}`, `${qtyLabel} × ${priceLabel}`)];
      if (decimalSign(ln.discountPercent) > 0) {
        bits.push(
          t(
            `${formatDecimalDisplay(ln.discountPercent)} % rabatt`,
            `${formatDecimalDisplay(ln.discountPercent)}% discount`,
          ),
        );
      }
      bits.push(t(`${ln.ratePercent} % mva`, `${ln.ratePercent}% VAT`));
      return {
        description: ln.description,
        meta: bits.join(' · '),
        amount: formatProposalAmount(ln.net, currency),
      };
    });
    const subBits = [t('Utkast · ikke lagret', 'Draft · not saved')];
    const buyerOrgnr = strVal(payload.buyer_orgnr);
    if (buyerOrgnr !== '') {
      subBits.push(t(`Org.nr. ${orgnummer(buyerOrgnr)}`, `Org. no. ${orgnummer(buyerOrgnr)}`));
    }
    const dueDate = strVal(payload.due_date);
    if (dueDate !== '') {
      subBits.push(t(`Forfall ${isoDate(dueDate)}`, `Due ${isoDate(dueDate)}`));
    } else if (parsedDueDays === 0) {
      subBits.push(t('Forfall på fakturadato', 'Due on invoice date'));
    } else {
      subBits.push(t(`Forfall om ${parsedDueDays} dager`, `Due in ${parsedDueDays} days`));
    }
    const primaryRows: CompactPreviewRow[] = [
      {
        label: t('Sum eks. mva', 'Excl. VAT'),
        value: formatProposalAmount(totals.totalEksMva, currency),
        numeric: true,
      },
      {
        label: t('Mva', 'VAT'),
        value: formatProposalAmount(totals.totalMva, currency),
        numeric: true,
      },
    ];
    const detailRows: CompactPreviewRow[] = [];
    if (buyerOrgnr !== '') {
      detailRows.push({ label: t('Org.nr.', 'Org. no.'), value: orgnummer(buyerOrgnr) });
    }
    if (noteTrimmed !== '') {
      detailRows.push({
        label: t('Merknad', 'Note'),
        value: noteTrimmed,
        stacked: true,
        noTranslate: true,
      });
    }
    payload.preview_card = {
      ...existingCard,
      title: buyerName,
      subtitle: subBits.join(' · '),
      amount: formatProposalAmount(totals.totalInklMva, currency),
      initials: counterpartyInitials(buyerName, 'FA'),
      lines: compactLines,
      primary_rows: primaryRows,
      detail_rows: detailRows,
    };
  }
  proposal.payload = payload;
  proposal.preview_total = totals.totalInklMva;
  if (oldBuyer !== buyerName) {
    proposal.title = t(`Faktura til ${buyerName}`, `Invoice to ${buyerName}`);
  }
  markProposalLocallyEdited(proposal);
  return { ok: true };
}

export interface QuoteQuickEditInput {
  buyerName: string;
  validDays: string;
  deliveryDate: string;
  introText: string;
  termsText: string;
  lines: EditableLineDraft[];
  defaultTaxCode?: string;
}

export function applyQuoteQuickEdit(
  proposal: ChatActionProposal,
  input: QuoteQuickEditInput,
): EditValidationResult {
  if (proposal.executed || isProposalExecuting(proposal)) {
    return {
      ok: false,
      error: t('Forslaget er allerede utført.', 'The proposal has already been executed.'),
    };
  }
  const payload = proposal.payload ?? {};
  const isOrder = payload.kind === 'ordrebekreftelse';
  const buyerName = input.buyerName.trim();
  if (buyerName === '') {
    return { ok: false, error: t('Oppgi kundenavn.', 'Enter a customer name.') };
  }
  let validDays = readValidDays(payload.valid_days, 30);
  if (!isOrder) {
    const validRaw = input.validDays.trim() || '30';
    if (!/^\d+$/.test(validRaw)) {
      return {
        ok: false,
        error: t(
          'Gyldighet må være mellom 1 og 365 dager.',
          'Validity must be between 1 and 365 days.',
        ),
      };
    }
    const parsed = Number.parseInt(validRaw, 10);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 365) {
      return {
        ok: false,
        error: t(
          'Gyldighet må være mellom 1 og 365 dager.',
          'Validity must be between 1 and 365 days.',
        ),
      };
    }
    validDays = parsed;
  }
  const deliveryDate = input.deliveryDate.trim();
  if (deliveryDate !== '' && !isValidIsoCalendarDate(deliveryDate)) {
    return {
      ok: false,
      error: t(
        'Leveringsdato må være en gyldig dato (ÅÅÅÅ-MM-DD).',
        'Delivery date must be a valid date (YYYY-MM-DD).',
      ),
    };
  }

  const defaultTaxCode = input.defaultTaxCode ?? '0';
  const existingLines = Array.isArray(payload.lines) ? payload.lines : [];
  const lineCheck = normalizeEditableLines(input.lines, existingLines, 'tilbud', defaultTaxCode);
  if (!lineCheck.ok) return lineCheck;

  const oldBuyer = strVal(payload.buyer_name);
  const oldValidDays = readValidDays(payload.valid_days, 30);
  if (oldBuyer !== '' && oldBuyer.toLowerCase() !== buyerName.toLowerCase()) {
    clearStaleBuyerIdentity(payload);
  }
  payload.buyer_name = buyerName;
  if (isOrder) {
    payload.delivery_date = deliveryDate !== '' ? deliveryDate : null;
  } else {
    payload.valid_days = validDays;
    if (validDays !== oldValidDays) delete payload.valid_until;
  }
  payload.intro_text = input.introText.trim() !== '' ? input.introText.trim() : null;
  payload.terms_text = input.termsText.trim() !== '' ? input.termsText.trim() : null;
  payload.lines = lineCheck.lines;

  const totals = calculateDocumentTotals(lineCheck.lines, { defaultTaxCode });
  const currency = proposalCurrencyCode(proposal);
  const existingCard = extractPreviewCard(proposal);
  const compactLines: CompactPreviewLine[] = totals.lines.map((ln) => {
    const qtyLabel = `${formatDecimalDisplay(ln.quantity)} ${ln.unitLabel}`;
    const priceLabel = formatProposalAmount(ln.unitPrice, currency);
    const bits = [t(`${qtyLabel} à ${priceLabel}`, `${qtyLabel} × ${priceLabel}`)];
    if (decimalSign(ln.discountPercent) > 0) {
      bits.push(
        t(
          `${formatDecimalDisplay(ln.discountPercent)} % rabatt`,
          `${formatDecimalDisplay(ln.discountPercent)}% discount`,
        ),
      );
    }
    bits.push(t(`${ln.ratePercent} % mva`, `${ln.ratePercent}% VAT`));
    return {
      description: ln.description,
      meta: bits.join(' · '),
      amount: formatProposalAmount(ln.net, currency),
    };
  });

  const subBits = [t('Utkast · ikke lagret', 'Draft · not saved')];
  const buyerOrgnr = strVal(payload.buyer_orgnr);
  if (buyerOrgnr !== '') {
    subBits.push(t(`Org.nr. ${orgnummer(buyerOrgnr)}`, `Org. no. ${orgnummer(buyerOrgnr)}`));
  }
  if (isOrder && deliveryDate !== '') {
    subBits.push(t(`Levering ${isoDate(deliveryDate)}`, `Delivery ${isoDate(deliveryDate)}`));
  } else if (!isOrder) {
    subBits.push(t(`Gyldig i ${validDays} dager`, `Valid for ${validDays} days`));
  }

  const primaryRows: CompactPreviewRow[] = [
    {
      label: t('Sum eks. mva', 'Excl. VAT'),
      value: formatProposalAmount(totals.totalEksMva, currency),
      numeric: true,
    },
    {
      label: t('Mva', 'VAT'),
      value: formatProposalAmount(totals.totalMva, currency),
      numeric: true,
    },
  ];
  if (isOrder) {
    if (deliveryDate !== '') {
      primaryRows.push({ label: t('Leveringsdato', 'Delivery date'), value: isoDate(deliveryDate) });
    }
  } else {
    primaryRows.push({
      label: t('Gyldighet', 'Validity'),
      value: t(`${validDays} dager`, `${validDays} days`),
    });
  }

  const detailRows: CompactPreviewRow[] = [];
  if (buyerOrgnr !== '') {
    detailRows.push({ label: t('Org.nr.', 'Org. no.'), value: orgnummer(buyerOrgnr) });
  }
  const ref = strVal(payload.buyer_reference);
  if (ref !== '') {
    detailRows.push({
      label: t('Deres referanse', 'Your reference'),
      value: ref,
      noTranslate: true,
    });
  }
  if (payload.intro_text) {
    detailRows.push({
      label: t('Innledning', 'Introduction'),
      value: String(payload.intro_text),
      stacked: true,
      noTranslate: true,
    });
  }
  if (payload.terms_text) {
    detailRows.push({
      label: t('Betingelser', 'Terms'),
      value: String(payload.terms_text),
      stacked: true,
      noTranslate: true,
    });
  }

  const updatedCard: CompactPreviewCard = {
    entity_kind: isOrder ? 'ordrebekreftelse' : 'tilbud',
    badge: isOrder ? t('Ordrebekreftelse', 'Order confirmation') : t('Tilbud', 'Quote'),
    title: buyerName,
    subtitle: subBits.join(' · '),
    amount: formatProposalAmount(totals.totalInklMva, currency),
    amount_caption: t('inkl. mva', 'incl. VAT'),
    initials: counterpartyInitials(buyerName, isOrder ? 'OR' : 'TI'),
    lines: compactLines,
    primary_rows: primaryRows,
    detail_rows: detailRows,
    callout: existingCard?.callout ?? null,
    confirm_label:
      existingCard?.confirm_label ??
      (isOrder
        ? t('Opprett ordrebekreftelse', 'Create order confirmation')
        : t('Opprett tilbudsutkast', 'Create quote draft')),
    open_label: existingCard?.open_label ?? t('Åpne i Tilbud og ordre', 'Open in Quotes & orders'),
  };

  payload.preview_card = updatedCard;
  proposal.payload = payload;
  proposal.preview_total = totals.totalInklMva;
  if (oldBuyer !== buyerName) {
    proposal.title = isOrder
      ? t(`Ordrebekreftelse til ${buyerName}`, `Order confirmation to ${buyerName}`)
      : t(`Tilbud til ${buyerName}`, `Quote to ${buyerName}`);
  }
  markProposalLocallyEdited(proposal);
  return { ok: true };
}

export interface ProductQuickEditInput {
  name: string;
  unitPrice: string;
  unit: string;
  taxCode: string;
  description: string;
  defaultTaxCode?: string;
}

export function applyProductQuickEdit(
  proposal: ChatActionProposal,
  input: ProductQuickEditInput,
): EditValidationResult {
  if (proposal.executed || isProposalExecuting(proposal)) {
    return {
      ok: false,
      error: t('Forslaget er allerede utført.', 'The proposal has already been executed.'),
    };
  }
  const name = input.name.trim();
  if (name === '') {
    return { ok: false, error: t('Oppgi produktnavn.', 'Enter a product name.') };
  }
  const unit = input.unit.trim() || 'stk';
  const taxCode = input.taxCode.trim() || (input.defaultTaxCode ?? '0');
  const prices = calculateProductPrices(input.unitPrice, taxCode);
  if (prices === null) {
    return {
      ok: false,
      error: t('Oppgi en gyldig pris eks. mva.', 'Enter a valid price excl. VAT.'),
    };
  }

  const payload = proposal.payload ?? {};
  const body =
    typeof payload.body === 'object' && payload.body !== null && !Array.isArray(payload.body)
      ? ({ ...(payload.body as Record<string, unknown>) } as Record<string, unknown>)
      : {};
  body.name = name;
  body.unit_price = prices.net;
  body.unit = unit;
  body.tax_code = taxCode;
  const descTrimmed = input.description.trim();
  if (descTrimmed !== '') {
    body.description = descTrimmed;
  } else {
    delete body.description;
  }
  payload.body = body;

  const existingCard = extractPreviewCard(proposal);
  const currency = proposalCurrencyCode(proposal);
  const preservedDetails = (existingCard?.detail_rows ?? []).filter(
    (row) => row.label !== 'Beskrivelse' && row.label !== 'Description',
  );
  if (descTrimmed !== '') {
    preservedDetails.unshift({
      label: t('Beskrivelse', 'Description'),
      value: descTrimmed,
      stacked: true,
      noTranslate: true,
    });
  }

  const updatedCard: CompactPreviewCard = {
    entity_kind: 'produkt',
    badge: existingCard?.badge ?? t('Produkt', 'Product'),
    title: name,
    subtitle: t(
      `Per ${unit} · ${prices.ratePercent} % mva`,
      `Per ${unit} · ${prices.ratePercent}% VAT`,
    ),
    amount: formatProposalAmount(prices.net, currency),
    amount_caption: t('eks. mva', 'excl. VAT'),
    initials: counterpartyInitials(name, 'PR'),
    lines: [],
    primary_rows: [
      {
        label: t('Pris inkl. mva', 'Price incl. VAT'),
        value: formatProposalAmount(prices.gross, currency),
        numeric: true,
      },
      {
        label: t('Mva', 'VAT'),
        value: t(
          `${prices.ratePercent} % mva (kode ${taxCode})`,
          `${prices.ratePercent}% VAT (code ${taxCode})`,
        ),
      },
      { label: t('Enhet', 'Unit'), value: unit },
    ],
    detail_rows: preservedDetails,
    callout: existingCard?.callout ?? null,
    confirm_label: existingCard?.confirm_label ?? t('Opprett produkt', 'Create product'),
    open_label: existingCard?.open_label ?? t('Åpne i Produkter', 'Open in Products'),
  };

  payload.preview_card = updatedCard;
  proposal.payload = payload;
  proposal.preview_total = prices.net;
  proposal.title = t(`Opprett produkt: ${name}`, `Create product: ${name}`);
  markProposalLocallyEdited(proposal);
  return { ok: true };
}

/** Build a `faktura_draft_prefill` handoff from a pending `utkast_faktura` proposal. */
export function buildFakturaHandoffFromProposal(
  companyId: number,
  proposal: ChatActionProposal,
  defaultTaxCode = '0',
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const payload = proposal.payload ?? {};
  const rawLines = Array.isArray(payload.lines) ? payload.lines : [];
  const draft: FakturaDraft = {
    party_id: typeof payload.party_id === 'number' ? payload.party_id : null,
    party_match: null,
    buyer_name: strVal(payload.buyer_name) || null,
    buyer_orgnr: strVal(payload.buyer_orgnr) || null,
    buyer_orgnr_source: null,
    buyer_address_line: strVal(payload.buyer_address_line) || null,
    buyer_postal_code: strVal(payload.buyer_postal_code) || null,
    buyer_city: strVal(payload.buyer_city) || null,
    buyer_is_business:
      typeof payload.buyer_is_business === 'boolean' ? payload.buyer_is_business : null,
    invoice_email: null,
    delivery_date: strVal(payload.delivery_date) || null,
    delivery_place: strVal(payload.delivery_place) || null,
    due_date: strVal(payload.due_date) || null,
    buyer_reference: strVal(payload.buyer_reference) || null,
    order_reference: strVal(payload.order_reference) || null,
    note: strVal(payload.note) || null,
    currency_code: proposalCurrencyCode(proposal),
    language: strVal(payload.language) || 'nb',
    edit_draft_id: typeof payload.draft_id === 'number' ? payload.draft_id : null,
    lines: rawLines
      .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
      .map((ln) => ({
        description: strVal(ln.description) || t('Linje', 'Line'),
        quantity: strVal(ln.quantity) || '1',
        unit_code: strVal(ln.unit_code) || 'EA',
        unit_price: strVal(ln.unit_price) || '0.00',
        tax_code: strVal(ln.tax_code) || defaultTaxCode,
      })),
    warnings: [...proposal.warnings],
  };
  return buildFakturaDraftPrefillHandoff(companyId, draft);
}

/** Build a `tilbud_fyll` handoff from a pending `utkast_tilbud` proposal. */
export function buildTilbudHandoffFromProposal(
  companyId: number,
  proposal: ChatActionProposal,
  defaultTaxCode = '0',
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const payload = proposal.payload ?? {};
  const rawLines = Array.isArray(payload.lines) ? payload.lines : [];
  const tilbud: TilbudPrefill = {
    quote_kind: payload.kind === 'ordrebekreftelse' ? 'ordrebekreftelse' : 'tilbud',
    party_id: typeof payload.party_id === 'number' ? payload.party_id : null,
    buyer_name: strVal(payload.buyer_name) || null,
    buyer_orgnr: strVal(payload.buyer_orgnr) || null,
    buyer_address_line: strVal(payload.buyer_address_line) || null,
    buyer_postal_code: strVal(payload.buyer_postal_code) || null,
    buyer_city: strVal(payload.buyer_city) || null,
    buyer_is_business:
      typeof payload.buyer_is_business === 'boolean' ? payload.buyer_is_business : null,
    buyer_reference: strVal(payload.buyer_reference) || null,
    delivery_date: strVal(payload.delivery_date) || null,
    valid_until: strVal(payload.valid_until) || null,
    lines: rawLines
      .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
      .map((ln) => ({
        description: strVal(ln.description) || t('Linje', 'Line'),
        quantity: strVal(ln.quantity) || '1',
        unit_code: strVal(ln.unit) || strVal(ln.unit_code) || 'stk',
        unit_price: strVal(ln.unit_price) || '0.00',
        tax_code: strVal(ln.tax_code) || defaultTaxCode,
      })),
    warnings: [...proposal.warnings],
  };
  return {
    kind: 'tilbud_fyll',
    companyId,
    tilbud,
    createdAt: Date.now(),
  };
}
