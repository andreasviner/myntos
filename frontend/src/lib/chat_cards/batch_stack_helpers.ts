/**
 * Pure metadata, heading, exact BigInt total, and SVG helpers for the
 * multi-action KI batch workbench (`inline_batch_stack.ts`).
 */

import { formatOreBigInt } from '../amount';
import type { Company } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { actionTypeLabel } from '../autopost';
import { getChatActionClarifications } from '../faktura/clarifications';
import { formatMoney } from '../faktura/labels';
import { kroner } from '../format';
import { t } from '../i18n';
import { canExecuteChatAction, extractPreviewCard } from './preview_card_types';
import { isProposalExecuting, parseCanonicalDecimalToOreBigInt } from './proposal_math';

const HIGH_RISK_API_PATH_RE =
  /\/(?:send(?:[-_a-z0-9]*)?|utsted(?:[-_a-z0-9]*)?|kredit(?:er|nota)|tapsfor(?:[-_a-z0-9]*)?|altinn|skattemelding|aarsregnskap|amelding|aksjonaer|mva\/meld[a-z0-9_-]*|betaling(?:er)?|innbetaling(?:er)?|utbetaling(?:er)?|innsend[a-z0-9_-]*|slett[a-z0-9_-]*|avslutt[a-z0-9_-]*|lukk[a-z0-9_-]*|reverser[a-z0-9_-]*|purring(?:er)?|inkasso[a-z0-9_-]*|lonnskjor[a-z0-9_-]*|autopost\/kjor|medlemmer|integrasjoner|api-nokler)(?:\/|$)/i;

function normalizePathForRiskCheck(rawPath: string): string {
  let current = rawPath.split(/[?#]/, 1)[0] ?? '';
  for (let pass = 0; pass < 3 && current.includes('%'); pass += 1) {
    try {
      const decoded = decodeURIComponent(current);
      if (decoded === current) break;
      current = decoded;
    } catch {
      break;
    }
  }
  return current.replace(/\/+/g, '/');
}

function makeSvgNode<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string>,
): SVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const node =
    typeof document.createElementNS === 'function'
      ? document.createElementNS(ns, tag)
      : (document.createElement(tag) as unknown as SVGElement);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, value);
  }
  return node;
}

export function makeBatchCheckSvg(): SVGElement {
  const svg = makeSvgNode('svg', {
    viewBox: '0 0 16 16',
    width: '13',
    height: '13',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    makeSvgNode('path', {
      d: 'M3.5 8.3L6.6 11.4L12.5 5.1',
      stroke: 'currentColor',
      'stroke-width': '2',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
    }),
  );
  return svg;
}

export function makeBatchChevronSvg(): SVGElement {
  const svg = makeSvgNode('svg', {
    class: 'compact-batch__chevron',
    viewBox: '0 0 16 16',
    width: '15',
    height: '15',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    makeSvgNode('path', {
      d: 'M4 6l4 4 4-4',
      stroke: 'currentColor',
      'stroke-width': '1.6',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
    }),
  );
  return svg;
}

export function strOrEmpty(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

export function proposalCurrency(proposal: ChatActionProposal): string {
  const raw = strOrEmpty(proposal.payload?.currency_code);
  return raw !== '' ? raw.toUpperCase() : 'NOK';
}

export function proposalKindKey(proposal: ChatActionProposal): string {
  if (proposal.action_type === 'utkast_faktura') return 'faktura';
  if (proposal.action_type === 'utkast_tilbud') {
    return proposal.payload?.kind === 'ordrebekreftelse' ? 'ordrebekreftelse' : 'tilbud';
  }
  if (proposal.action_type === 'api_utfor') {
    const card = extractPreviewCard(proposal);
    return card?.entity_kind || 'api_handling';
  }
  return proposal.action_type;
}

/** Crisp bilingual batch summary heading based on the items in the batch. */
export function batchHeadingLabel(proposals: readonly ChatActionProposal[]): string {
  const count = proposals.length;
  const kinds = new Set(proposals.map(proposalKindKey));
  if (kinds.size === 1) {
    const only = proposals[0] ? proposalKindKey(proposals[0]) : '';
    switch (only) {
      case 'faktura':
        return t(`${count} fakturautkast klare`, `${count} invoice drafts ready`);
      case 'tilbud':
        return t(`${count} tilbudsutkast klare`, `${count} quote drafts ready`);
      case 'ordrebekreftelse':
        return t(`${count} ordrebekreftelser klare`, `${count} order confirmations ready`);
      case 'produkt':
        return t(`${count} produkter klare`, `${count} products ready`);
      case 'kunde':
        return t(`${count} kunder klare`, `${count} customers ready`);
      case 'leverandor':
        return t(`${count} leverandører klare`, `${count} suppliers ready`);
      case 'prosjekt':
        return t(`${count} prosjekter klare`, `${count} projects ready`);
      case 'dimensjon':
        return t(`${count} avdelinger klare`, `${count} departments ready`);
      case 'konto':
        return t(`${count} kontoer klare`, `${count} accounts ready`);
      case 'utkast_manuelt_bilag':
        return t(`${count} bilagsforslag klare`, `${count} voucher proposals ready`);
      case 'utkast_kontantstrom':
        return t(`${count} betalinger klare`, `${count} payments ready`);
      case 'reverser_bilag':
        return t(`${count} reverseringer klare`, `${count} reversals ready`);
      default:
        break;
    }
  }
  return t(`${count} forslag klare`, `${count} proposals ready`);
}

/**
 * Compute exact combined total when 2+ proposals carry `preview_total` in the
 * same currency. Uses BigInt øre arithmetic (never float).
 */
export function computeBatchCombinedTotal(proposals: readonly ChatActionProposal[]): string | null {
  let sumOre = 0n;
  let counted = 0;
  let currency: string | null = null;
  for (const proposal of proposals) {
    if (proposal.preview_total === null || proposal.preview_total.trim() === '') continue;
    const ore = parseCanonicalDecimalToOreBigInt(proposal.preview_total);
    if (ore === null) continue;
    const itemCurrency = proposalCurrency(proposal);
    if (currency === null) {
      currency = itemCurrency;
    } else if (currency !== itemCurrency) {
      return null;
    }
    sumOre += ore;
    counted += 1;
  }
  if (counted < 2 || currency === null) return null;
  const formattedDecimal = formatOreBigInt(sumOre);
  return currency === 'NOK' ? kroner(formattedDecimal) : formatMoney(formattedDecimal, currency);
}

/**
 * Whether `proposal` is safe and eligible for sequential batch execution via
 * `Opprett alle (N)` / `Godkjenn alle (N)`.
 *
 * Excludes already-executed items, users lacking write permission, pending
 * clarifications, navigation-only prefills, reversals, DELETE calls, high-risk
 * flags, and any endpoint that sends/issues externally.
 */
export function isBatchExecutable(
  proposal: ChatActionProposal,
  company: Company | null | undefined,
): boolean {
  if (proposal.executed || isProposalExecuting(proposal)) return false;
  if (!canExecuteChatAction(company, proposal)) return false;
  if (
    proposal.action_type === 'reverser_bilag' ||
    proposal.action_type === 'forhandsfyll_fast_faktura'
  ) {
    return false;
  }
  if (getChatActionClarifications(proposal).length > 0) return false;
  if (proposal.action_type === 'api_utfor') {
    const payload = proposal.payload ?? {};
    const method = strOrEmpty(payload.method).toUpperCase();
    const path = strOrEmpty(payload.path);
    if (method === 'DELETE' || method === 'GET' || method === 'HEAD') return false;
    if (payload.high_risk === true || payload.risk === 'high') return false;
    if (path !== '' && HIGH_RISK_API_PATH_RE.test(normalizePathForRiskCheck(path))) return false;
  }
  return true;
}

export function isCreateLikeBatch(proposals: readonly ChatActionProposal[]): boolean {
  return proposals.every((p) => {
    if (p.action_type === 'utkast_faktura' || p.action_type === 'utkast_tilbud') return true;
    if (p.action_type === 'api_utfor') {
      const method = strOrEmpty(p.payload?.method).toUpperCase();
      return method === '' || method === 'POST';
    }
    return false;
  });
}

export interface RowSummaryMeta {
  badge: string;
  title: string;
  subtitle: string;
  amount: string | null;
}

export function extractRowSummary(proposal: ChatActionProposal): RowSummaryMeta {
  const hasClarifications = !proposal.executed && getChatActionClarifications(proposal).length > 0;
  const card = extractPreviewCard(proposal);
  if (card !== null) {
    return {
      badge: card.badge,
      title: card.title,
      subtitle: hasClarifications
        ? t('Trenger avklaring før lagring', 'Needs clarification before saving')
        : card.subtitle,
      amount: card.amount,
    };
  }

  const payload = proposal.payload ?? {};
  const currency = proposalCurrency(proposal);
  const amount =
    proposal.preview_total !== null && proposal.preview_total.trim() !== ''
      ? currency === 'NOK'
        ? kroner(proposal.preview_total)
        : formatMoney(proposal.preview_total, currency)
      : null;

  if (proposal.action_type === 'utkast_faktura') {
    const buyer = strOrEmpty(payload.buyer_name) || proposal.title;
    const rawLines = Array.isArray(payload.lines) ? payload.lines : [];
    const firstLine =
      rawLines.length > 0 && typeof rawLines[0] === 'object' && rawLines[0] !== null
        ? strOrEmpty((rawLines[0] as Record<string, unknown>).description)
        : '';
    const sub = hasClarifications
      ? t('Trenger avklaring før lagring', 'Needs clarification before saving')
      : rawLines.length > 1
        ? t(`${rawLines.length} linjer`, `${rawLines.length} lines`)
        : firstLine || t('Fakturautkast', 'Invoice draft');
    return {
      badge: t('Faktura', 'Invoice'),
      title: buyer,
      subtitle: sub,
      amount,
    };
  }

  if (proposal.action_type === 'utkast_tilbud') {
    const isOrder = payload.kind === 'ordrebekreftelse';
    const buyer = strOrEmpty(payload.buyer_name) || proposal.title;
    const sub = hasClarifications
      ? t('Trenger avklaring før lagring', 'Needs clarification before saving')
      : proposal.summary;
    return {
      badge: isOrder
        ? t('Ordrebekreftelse', 'Order confirmation')
        : t('Tilbud', 'Quote'),
      title: buyer,
      subtitle: sub,
      amount,
    };
  }

  return {
    badge: actionTypeLabel(proposal.action_type),
    title: proposal.title,
    subtitle: proposal.summary,
    amount,
  };
}
