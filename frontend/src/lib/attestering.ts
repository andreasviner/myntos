/**
 * Pure presentation and formatting helpers for purchase/expense approval flows (attestering).
 *
 * Kept free of DOM and network calls so status labels, tones, rule summaries,
 * queue counts, document-to-request indexing, and decimal input parsing can be
 * unit-tested directly with Vitest.
 */

import type {
  AttesteringDocumentKind,
  AttesteringRequest,
  AttesteringRequestStatus,
  AttesteringRequiredRole,
  AttesteringRule,
  AttesteringRuleDocumentKind,
} from './api';
import { kroner } from './format';
import { parseNorwegianAmount } from './number_parse';

export type StatusTone = 'ok' | 'warn' | 'danger' | 'muted';

export function attesteringStatusLabel(status: AttesteringRequestStatus): string {
  switch (status) {
    case 'venter':
      return 'Venter';
    case 'delvis_godkjent':
      return 'Delvis godkjent';
    case 'godkjent':
      return 'Godkjent';
    case 'avvist':
      return 'Avvist';
    case 'trukket':
      return 'Trukket';
  }
}

export function attesteringStatusTone(status: AttesteringRequestStatus): StatusTone {
  switch (status) {
    case 'godkjent':
      return 'ok';
    case 'venter':
    case 'delvis_godkjent':
      return 'warn';
    case 'avvist':
      return 'danger';
    case 'trukket':
      return 'muted';
  }
}

export function attesteringDocumentKindLabel(
  kind: AttesteringRuleDocumentKind | AttesteringDocumentKind,
): string {
  switch (kind) {
    case 'alle':
      return 'Alle dokumenter';
    case 'leverandorfaktura':
      return 'Leverandørfaktura';
    case 'reise':
      return 'Reiseregning / utlegg';
  }
}

export function attesteringRoleLabel(role: AttesteringRequiredRole): string {
  switch (role) {
    case 'owner':
      return 'Eier';
    case 'admin':
      return 'Administrator eller eier';
    case 'accountant':
      return 'Regnskapsfører / medlem';
    case 'member':
      return 'Medlem eller høyere';
  }
}

export function attesteringProgressLabel(
  req: Pick<AttesteringRequest, 'approvals_count' | 'required_approvals'>,
): string {
  return `${req.approvals_count} av ${req.required_approvals} godkjenninger`;
}

/**
 * Concise human-readable list of matching criteria for an approval rule.
 */
export function summarizeRuleConditions(
  rule: Pick<
    AttesteringRule,
    'document_kind' | 'min_amount' | 'max_amount' | 'party_name' | 'dimension_label'
  >,
): string[] {
  const parts: string[] = [attesteringDocumentKindLabel(rule.document_kind)];
  if (rule.min_amount !== null && rule.max_amount !== null) {
    parts.push(`${kroner(rule.min_amount)} til ${kroner(rule.max_amount)}`);
  } else if (rule.min_amount !== null) {
    parts.push(`Fra ${kroner(rule.min_amount)}`);
  } else if (rule.max_amount !== null) {
    parts.push(`Inntil ${kroner(rule.max_amount)}`);
  }
  if (rule.party_name) {
    parts.push(`Leverandør: ${rule.party_name}`);
  }
  if (rule.dimension_label) {
    parts.push(rule.dimension_label);
  }
  return parts;
}

export interface ApprovalQueueSummary {
  venter: number;
  delvis_godkjent: number;
  godkjent: number;
  avvist: number;
  actionable: number;
}

export function summarizeApprovalCounts(
  requests: readonly Pick<AttesteringRequest, 'status' | 'can_approve'>[],
): ApprovalQueueSummary {
  const counts: ApprovalQueueSummary = {
    venter: 0,
    delvis_godkjent: 0,
    godkjent: 0,
    avvist: 0,
    actionable: 0,
  };
  for (const req of requests) {
    if (req.status === 'venter') counts.venter += 1;
    else if (req.status === 'delvis_godkjent') counts.delvis_godkjent += 1;
    else if (req.status === 'godkjent') counts.godkjent += 1;
    else if (req.status === 'avvist') counts.avvist += 1;
    if (req.can_approve) counts.actionable += 1;
  }
  return counts;
}

/**
 * Map each document id of `kind` to its most relevant approval request.
 *
 * Active (`venter`, `delvis_godkjent`) and `godkjent` requests always take
 * priority over older rejected or withdrawn requests for the same document.
 */
export function latestRequestByDocument(
  requests: readonly AttesteringRequest[],
  kind: AttesteringDocumentKind,
): Map<number, AttesteringRequest> {
  const priority = (status: AttesteringRequestStatus): number => {
    switch (status) {
      case 'godkjent':
        return 3;
      case 'venter':
      case 'delvis_godkjent':
        return 2;
      case 'avvist':
        return 1;
      case 'trukket':
        return 0;
    }
  };
  const byDoc = new Map<number, AttesteringRequest>();
  for (const req of requests) {
    if (req.document_kind !== kind) continue;
    const prev = byDoc.get(req.document_id);
    if (
      prev === undefined ||
      priority(req.status) > priority(prev.status) ||
      (priority(req.status) === priority(prev.status) && req.id > prev.id)
    ) {
      byDoc.set(req.document_id, req);
    }
  }
  return byDoc;
}

/**
 * Whether a supplier invoice or travel claim can currently be submitted for approval.
 */
export function canSubmitDocumentForApproval(
  existing: Pick<AttesteringRequest, 'status'> | undefined,
): boolean {
  if (existing === undefined) return true;
  return existing.status === 'avvist' || existing.status === 'trukket';
}

/**
 * Normalise an optional Norwegian decimal string (e.g. "10 000,50" -> "10000.50").
 * Returns `null` when empty, or `{ error }` when malformed.
 */
export function parseOptionalAmountInput(
  raw: string,
): { value: string | null; error: string | null } {
  if (raw.trim() === '') {
    return { value: null, error: null };
  }
  const parsed = parseNorwegianAmount(raw, { decimals: 2, emptyAsZero: false });
  if (parsed === null || parsed.startsWith('-')) {
    return {
      value: null,
      error: 'Beløpet må være et positivt tall med høyst to desimaler (for eksempel 10000,00).',
    };
  }
  return { value: parsed, error: null };
}
