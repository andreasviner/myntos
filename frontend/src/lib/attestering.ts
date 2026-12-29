/**
 * Pure presentation and formatting helpers for purchase/expense approval flows (attestering).
 *
 * Kept free of DOM and network calls so status labels, tones, rule summaries,
 * queue counts, document-to-request indexing, and decimal input parsing can be
 * unit-tested directly with Vitest.
 */

import { parseDecimalToOreBigInt } from './amount';
import {
  ApiError,
  deleteAttesteringRule,
  updateAttesteringRule,
  type AttesteringDocumentKind,
  type AttesteringRequest,
  type AttesteringRequestStatus,
  type AttesteringRequiredRole,
  type AttesteringRule,
  type AttesteringRuleDocumentKind,
  type CreateAttesteringRulePayload,
  type Dimension,
  type Member,
  type Party,
  type SupplierInvoice,
  type TravelClaim,
} from './api';
import { refreshAfterWrite } from './async_guards';
import { clearStatus, createNode as node, setStatus } from './dom';
import { isoDate, kroner } from './format';
import { currentLocale, isEnglish, t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export const MAX_APPROVAL_RULE_PRIORITY = 1_000_000;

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

/** Localised status label for `/attestering/` UI (NB or EN). */
export function localizedAttesteringStatusLabel(status: AttesteringRequestStatus): string {
  if (!isEnglish()) return attesteringStatusLabel(status);
  switch (status) {
    case 'venter':
      return 'Pending';
    case 'delvis_godkjent':
      return 'Partially approved';
    case 'godkjent':
      return 'Approved';
    case 'avvist':
      return 'Rejected';
    case 'trukket':
      return 'Withdrawn';
  }
}

/** Localised document kind label for `/attestering/` UI (NB or EN). */
export function localizedAttesteringDocKindLabel(
  kind: AttesteringRuleDocumentKind | AttesteringDocumentKind,
): string {
  if (!isEnglish()) return attesteringDocumentKindLabel(kind);
  switch (kind) {
    case 'alle':
      return 'All documents';
    case 'leverandorfaktura':
      return 'Supplier invoice';
    case 'reise':
      return 'Travel claim / expense';
  }
}

/** Localised required-role label for `/attestering/` UI (NB or EN). */
export function localizedAttesteringRoleLabel(role: AttesteringRequiredRole): string {
  if (!isEnglish()) return attesteringRoleLabel(role);
  switch (role) {
    case 'owner':
      return 'Owner';
    case 'admin':
      return 'Administrator or owner';
    case 'accountant':
      return 'Accountant / member';
    case 'member':
      return 'Member or higher';
  }
}

/** Localised approval-rule condition summary joined with ` · `. */
export function localizedRuleConditionsText(
  rule: Pick<
    AttesteringRule,
    'document_kind' | 'min_amount' | 'max_amount' | 'party_name' | 'dimension_label'
  >,
): string {
  if (!isEnglish()) return summarizeRuleConditions(rule).join(' · ');
  const parts: string[] = [localizedAttesteringDocKindLabel(rule.document_kind)];
  if (rule.min_amount !== null && rule.max_amount !== null) {
    parts.push(`${kroner(rule.min_amount)} to ${kroner(rule.max_amount)}`);
  } else if (rule.min_amount !== null) {
    parts.push(`From ${kroner(rule.min_amount)}`);
  } else if (rule.max_amount !== null) {
    parts.push(`Up to ${kroner(rule.max_amount)}`);
  }
  if (rule.party_name) parts.push(`Supplier: ${rule.party_name}`);
  if (rule.dimension_label) parts.push(rule.dimension_label);
  return parts.join(' · ');
}

export type ApprovalRuleDraftResult =
  | { ok: true; payload: CreateAttesteringRulePayload }
  | { ok: false; error: string };

/**
 * Validate and normalise an approval rule form submission.
 *
 * Rejects blank priority (preventing `Number("") === 0` from silently turning a
 * cleared priority field into the highest possible priority `0`), enforces
 * `0 <= priority <= MAX_APPROVAL_RULE_PRIORITY`, and checks `min_amount <= max_amount`
 * in exact øre arithmetic.
 */
export function parseApprovalRuleDraft(input: {
  name: string;
  priorityRaw: string;
  active: boolean;
  documentKind: AttesteringRuleDocumentKind;
  minAmountRaw: string;
  maxAmountRaw: string;
  partyIdRaw: string;
  dimensionValueIdRaw: string;
  requiredRole: AttesteringRequiredRole;
  approverUserIdRaw: string;
  requireTwoApprovers: boolean;
  blockPaymentUntilApproved: boolean;
}): ApprovalRuleDraftResult {
  const name = input.name.trim();
  if (!name) {
    return {
      ok: false,
      error: t('Skriv inn et navn på regelen.', 'Enter a name for the rule.'),
    };
  }
  if (name.length > 120) {
    return {
      ok: false,
      error: t(
        'Regelnavnet kan være høyst 120 tegn.',
        'Rule name may be at most 120 characters.',
      ),
    };
  }

  const priorityTrimmed = input.priorityRaw.trim();
  if (priorityTrimmed === '' || !/^\d+$/.test(priorityTrimmed)) {
    return {
      ok: false,
      error: t(
        'Prioritet må være et heltall fra 0 og oppover.',
        'Priority must be a whole number of 0 or higher.',
      ),
    };
  }
  const priority = Number(priorityTrimmed);
  if (!Number.isSafeInteger(priority) || priority < 0 || priority > MAX_APPROVAL_RULE_PRIORITY) {
    return {
      ok: false,
      error: t(
        `Prioritet må være et heltall fra 0 til ${MAX_APPROVAL_RULE_PRIORITY}.`,
        `Priority must be a whole number from 0 to ${MAX_APPROVAL_RULE_PRIORITY}.`,
      ),
    };
  }

  const parsedMin = parseOptionalAmountInput(input.minAmountRaw);
  if (parsedMin.error !== null) {
    return {
      ok: false,
      error: t(
        parsedMin.error,
        'The amount must be a positive number with at most two decimal places (for example 10000.00).',
      ),
    };
  }
  const parsedMax = parseOptionalAmountInput(input.maxAmountRaw);
  if (parsedMax.error !== null) {
    return {
      ok: false,
      error: t(
        parsedMax.error,
        'The amount must be a positive number with at most two decimal places (for example 10000.00).',
      ),
    };
  }
  if (parsedMin.value !== null && parsedMax.value !== null) {
    const minOre = parseDecimalToOreBigInt(parsedMin.value);
    const maxOre = parseDecimalToOreBigInt(parsedMax.value);
    if (minOre !== null && maxOre !== null && maxOre < minOre) {
      return {
        ok: false,
        error: t(
          'Maksbeløp kan ikke være lavere enn minstebeløp.',
          'Maximum amount cannot be lower than minimum amount.',
        ),
      };
    }
  }

  return {
    ok: true,
    payload: {
      name,
      priority,
      active: input.active,
      document_kind: input.documentKind,
      min_amount: parsedMin.value,
      max_amount: parsedMax.value,
      party_id: input.partyIdRaw ? Number(input.partyIdRaw) : null,
      dimension_value_id: input.dimensionValueIdRaw ? Number(input.dimensionValueIdRaw) : null,
      required_role: input.requiredRole,
      approver_user_id: input.approverUserIdRaw ? Number(input.approverUserIdRaw) : null,
      require_two_approvers: input.requireTwoApprovers,
      block_payment_until_approved: input.blockPaymentUntilApproved,
    },
  };
}

/**
 * Set a `<select>` to an existing rule's ID without silently dropping it to `""`
 * when that supplier, inactive dimension value, or former approver is no longer
 * in the active option list.
 */
export function selectRuleOptionPreservingValue(
  select: HTMLSelectElement,
  id: number | null,
  fallbackLabel: string | null,
): void {
  for (const stale of [...select.querySelectorAll<HTMLOptionElement>('option[data-preserved="1"]')]) {
    stale.remove();
  }
  if (id === null) {
    select.value = '';
    return;
  }
  const target = String(id);
  const exists = [...select.options].some((opt) => opt.value === target);
  if (!exists) {
    const preserved = document.createElement('option');
    preserved.value = target;
    preserved.dataset.preserved = '1';
    if (fallbackLabel) preserved.dataset.preservedLabel = fallbackLabel;
    preserved.textContent = fallbackLabel
      ? t(`${fallbackLabel} (eksisterende)`, `${fallbackLabel} (existing)`)
      : t(`Eksisterende valg (#${id})`, `Existing selection (#${id})`);
    select.append(preserved);
  }
  select.value = target;
}

function capturePreservedSelection(
  select: HTMLSelectElement,
): { value: string; preservedLabel: string | null; wasPreserved: boolean } {
  const value = select.value;
  if (!value) return { value: '', preservedLabel: null, wasPreserved: false };
  const selected = [...select.options].find((opt) => opt.value === value);
  return {
    value,
    preservedLabel: selected?.dataset.preservedLabel ?? selected?.textContent ?? null,
    wasPreserved: selected?.dataset.preserved === '1',
  };
}

function restoreSelectionPreservingInactive(
  select: HTMLSelectElement,
  prev: { value: string; preservedLabel: string | null; wasPreserved: boolean },
): void {
  if (!prev.value) {
    select.value = '';
    return;
  }
  if ([...select.options].some((opt) => opt.value === prev.value)) {
    select.value = prev.value;
    return;
  }
  const numericId = /^\d+$/.test(prev.value) ? Number(prev.value) : null;
  if (prev.wasPreserved && numericId !== null) {
    selectRuleOptionPreservingValue(select, numericId, prev.preservedLabel);
  }
}

/**
 * Populate the supplier, dimension, and designated-approver `<select>` controls
 * in the approval-rule form while preserving any active `data-preserved="1"`
 * selection (e.g. during a `LANG_EVENT` toggle mid-edit) so inactive filters
 * are never silently widened to `null`.
 */
export function populateApprovalRuleSelects(deps: {
  partySelect: HTMLSelectElement;
  dimSelect: HTMLSelectElement;
  approverSelect: HTMLSelectElement;
  suppliers: readonly Party[];
  dimensions: readonly Dimension[];
  members: readonly Member[];
}): void {
  const prevParty = capturePreservedSelection(deps.partySelect);
  deps.partySelect.replaceChildren();
  const anyParty = node('option', t('Alle leverandører', 'All suppliers'));
  anyParty.value = '';
  deps.partySelect.append(anyParty);
  for (const party of deps.suppliers) {
    const opt = node('option', party.name);
    opt.value = String(party.id);
    opt.setAttribute('data-no-translate', '');
    deps.partySelect.append(opt);
  }
  restoreSelectionPreservingInactive(deps.partySelect, prevParty);

  const prevDim = capturePreservedSelection(deps.dimSelect);
  deps.dimSelect.replaceChildren();
  const anyDim = node('option', t('Alle avdelinger og prosjekter', 'All departments and projects'));
  anyDim.value = '';
  deps.dimSelect.append(anyDim);
  for (const dim of deps.dimensions) {
    if (!dim.is_active) continue;
    for (const val of dim.values) {
      if (!val.is_active) continue;
      const opt = node('option', `${dim.description}: ${val.description} (${val.value})`);
      opt.value = String(val.id);
      opt.setAttribute('data-no-translate', '');
      deps.dimSelect.append(opt);
    }
  }
  restoreSelectionPreservingInactive(deps.dimSelect, prevDim);

  const prevApprover = capturePreservedSelection(deps.approverSelect);
  deps.approverSelect.replaceChildren();
  const anyApprover = node(
    'option',
    t('Ingen bestemt (styres av påkrevd rolle)', 'None specified (controlled by required role)'),
  );
  anyApprover.value = '';
  deps.approverSelect.append(anyApprover);
  for (const member of deps.members) {
    if (!member.permissions?.includes('ledger:write')) continue;
    const opt = node('option', `${member.full_name} (${member.email})`);
    opt.value = String(member.user_id);
    opt.setAttribute('data-no-translate', '');
    deps.approverSelect.append(opt);
  }
  restoreSelectionPreservingInactive(deps.approverSelect, prevApprover);
}

/** Populate the document picker inside `/attestering/`'s quick submit drawer. */
export function populateSubmitDocumentSelect(deps: {
  kind: AttesteringDocumentKind;
  docSelect: HTMLSelectElement;
  allRequests: readonly AttesteringRequest[];
  openInvoices: readonly SupplierInvoice[];
  openClaims: readonly TravelClaim[];
}): void {
  deps.docSelect.replaceChildren();
  const byDoc = latestRequestByDocument(deps.allRequests, deps.kind);
  let count = 0;

  if (deps.kind === 'leverandorfaktura') {
    const eligible = deps.openInvoices.filter((inv) =>
      canSubmitDocumentForApproval(byDoc.get(inv.id)),
    );
    for (const inv of eligible) {
      const label = t(
        `${inv.supplier_name} · nr. ${inv.invoice_number} · ${kroner(inv.gross_amount)} (forfall ${isoDate(inv.due_date)})`,
        `${inv.supplier_name} · no. ${inv.invoice_number} · ${kroner(inv.gross_amount)} (due ${isoDate(inv.due_date)})`,
      );
      const opt = node('option', label);
      opt.value = String(inv.id);
      opt.setAttribute('data-no-translate', '');
      deps.docSelect.append(opt);
      count += 1;
    }
  } else {
    const eligible = deps.openClaims.filter(
      (claim) =>
        claim.status !== 'reversert' && canSubmitDocumentForApproval(byDoc.get(claim.id)),
    );
    for (const claim of eligible) {
      const label =
        `#${claim.claim_number} ${claim.title} (${claim.claimant_name}) · ` +
        `${kroner(claim.total_amount)}`;
      const opt = node('option', label);
      opt.value = String(claim.id);
      opt.setAttribute('data-no-translate', '');
      deps.docSelect.append(opt);
      count += 1;
    }
  }

  if (count === 0) {
    const emptyOpt = node(
      'option',
      deps.kind === 'leverandorfaktura'
        ? t(
            'Ingen ubetalte leverandørfakturaer som mangler attestering',
            'No unpaid supplier invoices awaiting approval',
          )
        : t(
            'Ingen reiseregninger eller utlegg som mangler attestering',
            'No travel or expense claims awaiting approval',
          ),
    );
    emptyOpt.value = '';
    deps.docSelect.append(emptyOpt);
  }
}

/** Format an ISO timestamp in the active UI locale for approval history lines. */
export function formatApprovalTimestamp(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat(currentLocale(), {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(parsed);
}

export interface AttesteringRuleCardDeps {
  companyId: number;
  mayManage: () => boolean;
  ruleListStatus: HTMLElement;
  onEdit: (rule: AttesteringRule) => void;
  onDeletedIfEditing: (ruleId: number) => void;
  refreshRules: (throwOnError?: boolean) => Promise<void>;
}

/** Build one approval-rule card with fail-closed edit/toggle/delete actions. */
export function renderAttesteringRuleCard(
  rule: AttesteringRule,
  deps: AttesteringRuleCardDeps,
): HTMLElement {
  const card = node('article', undefined, 'rule-card');
  const top = node('div', undefined, 'rule-top');
  const left = node('div');
  const titleRow = node('div', undefined, 'title-row');

  const heading = node('span', rule.name, 'card-heading');
  heading.setAttribute('data-no-translate', '');
  titleRow.append(heading);

  const prioBadge = node(
    'span',
    t(`Prioritet ${rule.priority}`, `Priority ${rule.priority}`),
    'badge',
  );
  prioBadge.dataset.tone = 'muted';
  titleRow.append(prioBadge);

  if (!rule.active) {
    const inactiveBadge = node('span', t('Inaktiv', 'Inactive'), 'badge');
    inactiveBadge.dataset.tone = 'muted';
    titleRow.append(inactiveBadge);
  }
  if (rule.require_two_approvers) {
    const twoBadge = node('span', t('To-trinns', 'Two-step'), 'badge');
    twoBadge.dataset.tone = 'warn';
    titleRow.append(twoBadge);
  }
  if (rule.block_payment_until_approved) {
    const blockBadge = node('span', t('Blokkerer betaling', 'Blocks payment'), 'badge');
    blockBadge.dataset.tone = 'danger';
    titleRow.append(blockBadge);
  }

  const condLine = localizedRuleConditionsText(rule);
  const reqRoleText = localizedAttesteringRoleLabel(rule.required_role);
  const approverLine = rule.approver_name
    ? t(
        `Bestemt godkjenner: ${rule.approver_name} (rollekrav: ${reqRoleText})`,
        `Designated approver: ${rule.approver_name} (required role: ${reqRoleText})`,
      )
    : t(`Godkjennes av: ${reqRoleText}`, `Approved by: ${reqRoleText}`);

  left.append(titleRow, node('p', condLine, 'meta-line'), node('p', approverLine, 'meta-line'));
  top.append(left);
  card.append(top);

  const actions = node('div', undefined, 'card-actions');
  const editBtn = node('button', t('Rediger', 'Edit'), 'btn btn-ghost btn-small');
  editBtn.type = 'button';

  const toggleBtn = node(
    'button',
    rule.active ? t('Deaktiver', 'Deactivate') : t('Aktiver', 'Activate'),
    'btn btn-ghost btn-small',
  );
  toggleBtn.type = 'button';

  const delBtn = node('button', t('Slett', 'Delete'), 'btn btn-ghost btn-small');
  delBtn.type = 'button';

  let ruleActionInFlight = false;
  const setRuleCardBusy = (busy: boolean): void => {
    ruleActionInFlight = busy;
    editBtn.disabled = busy;
    toggleBtn.disabled = busy;
    delBtn.disabled = busy;
  };

  editBtn.addEventListener('click', () => {
    if (ruleActionInFlight || !deps.mayManage()) return;
    deps.onEdit(rule);
  });

  toggleBtn.addEventListener('click', () => {
    if (ruleActionInFlight || !deps.mayManage()) return;
    setRuleCardBusy(true);
    clearStatus(deps.ruleListStatus);
    void updateAttesteringRule(deps.companyId, rule.id, { active: !rule.active })
      .then(() =>
        refreshAfterWrite(
          () => deps.refreshRules(true),
          deps.ruleListStatus,
          rule.active
            ? t(`Deaktiverte regelen «${rule.name}».`, `Deactivated rule "${rule.name}".`)
            : t(`Aktiverte regelen «${rule.name}».`, `Activated rule "${rule.name}".`),
        ),
      )
      .catch((error: unknown) => {
        setRuleCardBusy(false);
        setStatus(
          deps.ruleListStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke oppdatert regelen.', 'Could not update the rule.'),
        );
      });
  });

  delBtn.addEventListener('click', () => {
    if (ruleActionInFlight || !deps.mayManage()) return;
    if (
      !window.confirm(
        t(`Slette attesteringsregelen «${rule.name}»?`, `Delete approval rule "${rule.name}"?`),
      )
    )
      return;
    setRuleCardBusy(true);
    clearStatus(deps.ruleListStatus);
    void deleteAttesteringRule(deps.companyId, rule.id)
      .then(() => {
        deps.onDeletedIfEditing(rule.id);
        return refreshAfterWrite(
          () => deps.refreshRules(true),
          deps.ruleListStatus,
          t(`Slettet regelen «${rule.name}».`, `Deleted rule "${rule.name}".`),
        );
      })
      .catch((error: unknown) => {
        setRuleCardBusy(false);
        setStatus(
          deps.ruleListStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke slettet regelen.', 'Could not delete the rule.'),
        );
      });
  });

  actions.append(editBtn, toggleBtn, delBtn);
  card.append(actions);
  return card;
}
