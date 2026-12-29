/**
 * Payload parsers and validators for `/avtaler/` (contracts, leases, and KPI adjustments).
 *
 * Uses `number_parse.ts` so currency suffixes ("12 500 kr") and Norwegian thousands
 * grouping ("45.000") parse cleanly while invalid input surfaces an error instead of
 * silently saving `0.00`.
 */

import { parseDecimalToOreBigInt } from './amount';
import { ApiError } from './api';
import {
  deleteContract,
  deleteControlChecklist,
  deletePropertyLease,
  signControlChecklist,
  updateContract,
  updateControlChecklistItem,
  type ChecklistItemResult,
  type ChecklistKind,
  type CompanyContract,
  type ContractKind,
  type ControlChecklist,
  type PropertyLease,
} from './api_spesial';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from './async_guards';
import { el, setStatus } from './dom';
import { formatDecimalDisplay, isoDate, kroner } from './format';
import { t, translateText } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';
import {
  CHECKLIST_KIND_LABELS,
  CHECKLIST_RESULT_LABELS,
  CHECKLIST_STATUS_LABELS,
  CONTRACT_KIND_LABELS,
  CONTRACT_STATUS_LABELS,
  summarizeChecklist,
} from './spesial';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

const MAX_NOTICE_DAYS = 3650;
const MAX_CPI_ORE = 99_999_999n; // 999999.99 (matches Numeric(8, 2))
const HUNDRED_PERCENT_ORE = 10_000n; // 100.00 %

function normaliseNonNegativeZero(value: string): string {
  return value.startsWith('-') && parseDecimalToOreBigInt(value) === 0n ? '0.00' : value;
}

function assertNonNegative(
  value: string,
  labelNb: string,
  labelEn: string,
): ParseResult<string> {
  const ore = parseDecimalToOreBigInt(value);
  if (ore === null || ore < 0n) {
    return {
      ok: false,
      error: t(
        `${labelNb} kan ikke være negativt.`,
        `${labelEn} cannot be negative.`,
      ),
    };
  }
  return { ok: true, value: normaliseNonNegativeZero(value) };
}

function assertPositiveCpi(value: string, labelNb: string, labelEn: string): ParseResult<string> {
  const ore = parseDecimalToOreBigInt(value);
  if (ore === null || ore <= 0n) {
    return {
      ok: false,
      error: t(
        `${labelNb} må være større enn null.`,
        `${labelEn} must be greater than zero.`,
      ),
    };
  }
  if (ore > MAX_CPI_ORE) {
    return {
      ok: false,
      error: t(`${labelNb} er for høy.`, `${labelEn} is too high.`),
    };
  }
  return { ok: true, value };
}

export function parseContractDraft(input: {
  title: string;
  counterpartyName: string;
  contractKind: ContractKind;
  startDate: string;
  endDate: string;
  noticeDaysRaw: string;
  autoRenews: boolean;
  annualValueRaw: string;
  notes: string;
}): ParseResult<{
  title: string;
  counterparty_name: string;
  contract_kind: ContractKind;
  start_date: string;
  end_date: string | null;
  notice_days: number;
  auto_renews: boolean;
  annual_value_nok: string | null;
  notes: string | null;
}> {
  const title = input.title.trim();
  const counterpartyName = input.counterpartyName.trim();
  if (!title || !counterpartyName) {
    return {
      ok: false,
      error: t('Tittel og motpart må fylles ut.', 'Title and counterparty must be filled in.'),
    };
  }
  if (!input.startDate) {
    return {
      ok: false,
      error: t('Startdato må fylles ut.', 'Start date must be filled in.'),
    };
  }
  if (input.endDate && input.endDate < input.startDate) {
    return {
      ok: false,
      error: t('Sluttdato kan ikke være før startdato.', 'End date cannot be before start date.'),
    };
  }

  const noticeTrimmed = input.noticeDaysRaw.trim();
  let noticeDays = 0;
  if (noticeTrimmed !== '') {
    if (!/^\d+$/.test(noticeTrimmed)) {
      return {
        ok: false,
        error: t(
          'Oppsigelsesfrist (dager) må være et heltall fra 0 til 3650.',
          'Notice period (days) must be a whole number from 0 to 3650.',
        ),
      };
    }
    noticeDays = Number(noticeTrimmed);
    if (!Number.isSafeInteger(noticeDays) || noticeDays > MAX_NOTICE_DAYS) {
      return {
        ok: false,
        error: t(
          'Oppsigelsesfrist (dager) må være et heltall fra 0 til 3650.',
          'Notice period (days) must be a whole number from 0 to 3650.',
        ),
      };
    }
  }

  const annual = parseOptionalFormDecimalField(
    input.annualValueRaw,
    'årlig beløp',
    'annual amount',
    { decimals: 2 },
  );
  if (!annual.ok) return annual;
  let annualValue: string | null = null;
  if (annual.value !== null) {
    const checked = assertNonNegative(annual.value, 'Årlig avtaleverdi', 'Annual contract value');
    if (!checked.ok) return checked;
    annualValue = checked.value;
  }

  return {
    ok: true,
    value: {
      title,
      counterparty_name: counterpartyName,
      contract_kind: input.contractKind,
      start_date: input.startDate,
      end_date: input.endDate || null,
      notice_days: noticeDays,
      auto_renews: input.autoRenews,
      annual_value_nok: annualValue,
      notes: input.notes.trim() || null,
    },
  };
}

export function parseLeaseDraft(input: {
  propertyName: string;
  unitLabel: string;
  tenantPartyId: number;
  startDate: string;
  monthlyRentRaw: string;
  monthlySharedCostRaw: string;
  vatApplicable: boolean;
  depositAmountRaw: string;
  depositAccount: string;
  cpiBaseIndexRaw: string;
}): ParseResult<{
  property_name: string;
  unit_label: string;
  tenant_party_id: number;
  start_date: string;
  monthly_rent_nok: string;
  monthly_shared_cost_nok: string;
  vat_applicable: boolean;
  deposit_amount_nok: string;
  deposit_account: string | null;
  cpi_base_index: string;
}> {
  const propertyName = input.propertyName.trim();
  const unitLabel = input.unitLabel.trim();
  if (!propertyName || !unitLabel) {
    return {
      ok: false,
      error: t(
        'Eiendomsnavn og enhet/lokale må fylles ut.',
        'Property name and unit/premises must be filled in.',
      ),
    };
  }
  if (!Number.isInteger(input.tenantPartyId) || input.tenantPartyId < 1) {
    return {
      ok: false,
      error: t(
        'Velg en leietaker (kunde) før du lagrer leieforholdet.',
        'Select a tenant (customer) before saving the lease.',
      ),
    };
  }
  if (!input.startDate) {
    return {
      ok: false,
      error: t('Startdato må fylles ut.', 'Start date must be filled in.'),
    };
  }

  const rent = parseFormDecimalField(input.monthlyRentRaw, 'månedlig husleie', 'monthly rent', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!rent.ok) return rent;
  const rentChecked = assertNonNegative(rent.value, 'Månedlig husleie', 'Monthly rent');
  if (!rentChecked.ok) return rentChecked;

  const shared = parseFormDecimalField(
    input.monthlySharedCostRaw,
    'felleskostnader per måned',
    'monthly shared costs',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!shared.ok) return shared;
  const sharedChecked = assertNonNegative(shared.value, 'Felleskostnader', 'Shared costs');
  if (!sharedChecked.ok) return sharedChecked;

  const deposit = parseFormDecimalField(
    input.depositAmountRaw,
    'depositum',
    'deposit amount',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!deposit.ok) return deposit;
  const depositChecked = assertNonNegative(deposit.value, 'Depositum', 'Deposit amount');
  if (!depositChecked.ok) return depositChecked;

  // Match backend `CreateLeaseRequest.cpi_base_index` default (`100.00`, `gt=0`)
  // instead of sending `'0.00'` when left blank.
  const cpi = parseFormDecimalField(
    input.cpiBaseIndexRaw,
    'KPI-grunnindeks',
    'CPI base index',
    { decimals: 2, emptyAsZero: true, zeroValue: '100.00' },
  );
  if (!cpi.ok) return cpi;
  const cpiChecked = assertPositiveCpi(cpi.value, 'KPI-basisindeks', 'CPI base index');
  if (!cpiChecked.ok) return cpiChecked;

  return {
    ok: true,
    value: {
      property_name: propertyName,
      unit_label: unitLabel,
      tenant_party_id: input.tenantPartyId,
      start_date: input.startDate,
      monthly_rent_nok: rentChecked.value,
      monthly_shared_cost_nok: sharedChecked.value,
      vat_applicable: input.vatApplicable,
      deposit_amount_nok: depositChecked.value,
      deposit_account: input.depositAccount.trim() || null,
      cpi_base_index: cpiChecked.value,
    },
  };
}

export function parseKpiAdjustmentDraft(input: {
  newCpiIndexRaw: string;
  sharePercentRaw: string;
  bruk: boolean;
}): ParseResult<{
  new_cpi_index: string;
  share_percent: string;
  bruk: boolean;
}> {
  const idx = parseFormDecimalField(input.newCpiIndexRaw, 'ny KPI-indeks', 'new CPI index', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!idx.ok) return idx;
  const idxChecked = assertPositiveCpi(idx.value, 'Ny KPI-indeks', 'New CPI index');
  if (!idxChecked.ok) return idxChecked;

  const share = parseFormDecimalField(
    input.sharePercentRaw,
    'justeringsandel (%)',
    'adjustment share (%)',
    { decimals: 2, emptyAsZero: true, zeroValue: '100.00' },
  );
  if (!share.ok) return share;
  const shareOre = parseDecimalToOreBigInt(share.value);
  if (shareOre === null || shareOre <= 0n || shareOre > HUNDRED_PERCENT_ORE) {
    return {
      ok: false,
      error: t(
        'KPI-justeringsandel må være mellom 0,01 og 100 prosent.',
        'CPI adjustment share must be between 0.01 and 100 percent.',
      ),
    };
  }

  return {
    ok: true,
    value: {
      new_cpi_index: idxChecked.value,
      share_percent: share.value,
      bruk: input.bruk,
    },
  };
}

export function parseRentInvoicePeriod(input: {
  yearRaw: string;
  monthRaw: string;
}): ParseResult<{ year: number; month: number }> {
  const yearTrim = input.yearRaw.trim();
  const monthTrim = input.monthRaw.trim();
  const year = /^\d+$/.test(yearTrim) ? Number(yearTrim) : Number.NaN;
  const month = /^\d+$/.test(monthTrim) ? Number(monthTrim) : Number.NaN;
  if (!Number.isInteger(year) || year < 2000 || year > 2100) {
    return {
      ok: false,
      error: t(
        'Faktureringsår må være mellom 2000 og 2100.',
        'Billing year must be between 2000 and 2100.',
      ),
    };
  }
  if (!Number.isInteger(month) || month < 1 || month > 12) {
    return {
      ok: false,
      error: t(
        'Faktureringsmåned må være mellom 1 og 12.',
        'Billing month must be between 1 and 12.',
      ),
    };
  }
  return { ok: true, value: { year, month } };
}

export function parseChecklistDraft(input: {
  title: string;
  checklistKind: ChecklistKind;
  promptsRaw: string;
}): ParseResult<{ title: string; checklist_kind: ChecklistKind; prompts: string[] }> {
  const title = input.title.trim();
  if (!title) {
    return {
      ok: false,
      error: t('Tittel på kontrollskjemaet må fylles ut.', 'Checklist title must be filled in.'),
    };
  }
  const prompts = input.promptsRaw
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
  if (prompts.length > 100) {
    return {
      ok: false,
      error: t(
        'Et kontrollskjema kan ha høyst 100 kontrollpunkter.',
        'A checklist can have at most 100 items.',
      ),
    };
  }
  return {
    ok: true,
    value: {
      title,
      checklist_kind: input.checklistKind,
      prompts,
    },
  };
}

export function readContractFormFromDom(): ReturnType<typeof parseContractDraft> {
  return parseContractDraft({
    title: el<HTMLInputElement>('#ct-title').value,
    counterpartyName: el<HTMLInputElement>('#ct-cp').value,
    contractKind: el<HTMLSelectElement>('#ct-kind').value as ContractKind,
    startDate: el<HTMLInputElement>('#ct-start').value,
    endDate: el<HTMLInputElement>('#ct-end').value,
    noticeDaysRaw: el<HTMLInputElement>('#ct-notice').value,
    autoRenews: el<HTMLInputElement>('#ct-autorenew').checked,
    annualValueRaw: el<HTMLInputElement>('#ct-value').value,
    notes: el<HTMLInputElement>('#ct-notes').value,
  });
}

export function readLeaseFormFromDom(): ReturnType<typeof parseLeaseDraft> {
  return parseLeaseDraft({
    propertyName: el<HTMLInputElement>('#ls-prop').value,
    unitLabel: el<HTMLInputElement>('#ls-unit').value,
    tenantPartyId: Number(el<HTMLSelectElement>('#ls-tenant').value),
    startDate: el<HTMLInputElement>('#ls-start').value,
    monthlyRentRaw: el<HTMLInputElement>('#ls-rent').value,
    monthlySharedCostRaw: el<HTMLInputElement>('#ls-shared').value,
    vatApplicable: el<HTMLInputElement>('#ls-vat').checked,
    depositAmountRaw: el<HTMLInputElement>('#ls-deposit').value,
    depositAccount: el<HTMLInputElement>('#ls-dep-acc').value,
    cpiBaseIndexRaw: el<HTMLInputElement>('#ls-cpi').value,
  });
}

export function readKpiFormFromDom(bruk: boolean): ReturnType<typeof parseKpiAdjustmentDraft> {
  return parseKpiAdjustmentDraft({
    newCpiIndexRaw: el<HTMLInputElement>('#kpi-new-idx').value,
    sharePercentRaw: el<HTMLInputElement>('#kpi-share').value,
    bruk,
  });
}

export interface ChecklistCardDeps {
  companyId: number;
  mayWrite: () => boolean;
  statusEl: HTMLElement;
  refreshChecklists: () => Promise<void>;
}

/**
 * Build one HMS / control checklist card with read-only lock for signed
 * checklists, dirty-checked item saves, and guarded sign-off.
 */
export function renderChecklistCard(c: ControlChecklist, deps: ChecklistCardDeps): HTMLDivElement {
  const card = document.createElement('div');
  card.className = 'chk-card';
  const summary = summarizeChecklist(c.items);
  const editable = deps.mayWrite() && c.status === 'apen';
  let cardActionInFlight = false;
  let delBtn: HTMLButtonElement | null = null;
  let signBtnEl: HTMLButtonElement | null = null;
  const setCardBusy = (busy: boolean): void => {
    cardActionInFlight = busy;
    if (delBtn !== null) delBtn.disabled = busy;
    if (signBtnEl !== null) signBtnEl.disabled = busy || !summary.canSign;
  };

  const head = document.createElement('div');
  head.className = 'chk-head';
  const left = document.createElement('div');
  const h3 = document.createElement('h3');
  const kindLabel = translateText(CHECKLIST_KIND_LABELS[c.checklist_kind] ?? c.checklist_kind);
  const titleSpan = document.createElement('span');
  titleSpan.setAttribute('data-no-translate', '');
  titleSpan.textContent = c.title;
  h3.append(titleSpan, ` (${kindLabel})`);

  const meta = document.createElement('p');
  meta.className = 'card-hint';
  const statusText = translateText(CHECKLIST_STATUS_LABELS[c.status] ?? c.status);
  meta.textContent =
    t(
      `Status: ${statusText} | OK: ${summary.ok}, Avvik: ${summary.avvik}, Venter: ${summary.venter}`,
      `Status: ${statusText} | OK: ${summary.ok}, Deviations: ${summary.avvik}, Pending: ${summary.venter}`,
    ) +
    (c.signed_by_name
      ? t(` | Signert av ${c.signed_by_name}`, ` | Signed by ${c.signed_by_name}`)
      : '');
  left.append(h3, meta);
  head.appendChild(left);

  if (deps.mayWrite()) {
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'btn btn-ghost btn-small';
    del.textContent = t('Slett', 'Delete');
    delBtn = del;
    del.addEventListener('click', () => {
      if (cardActionInFlight || !deps.mayWrite()) return;
      if (
        !window.confirm(
          t(`Slette kontrollskjema «${c.title}»?`, `Delete control checklist "${c.title}"?`),
        )
      ) {
        return;
      }
      setCardBusy(true);
      void deleteControlChecklist(deps.companyId, c.id)
        .then(() =>
          refreshAfterWrite(
            deps.refreshChecklists,
            deps.statusEl,
            t('Kontrollskjemaet er slettet.', 'Checklist deleted.'),
          ),
        )
        .catch((err: unknown) => {
          setCardBusy(false);
          setStatus(
            deps.statusEl,
            err instanceof ApiError
              ? err.message
              : t('Klarte ikke å slette kontrollskjemaet.', 'Could not delete checklist.'),
          );
        });
    });
    head.appendChild(del);
  }
  card.appendChild(head);

  for (const item of c.items) {
    const row = document.createElement('div');
    row.className = 'chk-item';
    const prompt = document.createElement('span');
    prompt.setAttribute('data-no-translate', '');
    prompt.textContent = item.prompt;

    const sel = document.createElement('select');
    sel.disabled = !editable;
    for (const [k, label] of Object.entries(CHECKLIST_RESULT_LABELS)) {
      const opt = document.createElement('option');
      opt.value = k;
      opt.textContent = translateText(label);
      opt.selected = item.result === k;
      sel.appendChild(opt);
    }

    const comment = document.createElement('input');
    comment.type = 'text';
    comment.maxLength = 1000;
    comment.placeholder = t('Kommentar', 'Comment');
    comment.value = item.comment ?? '';
    comment.disabled = !editable;

    let savedResult: string = item.result;
    let savedComment: string = (item.comment ?? '').trim();
    let itemInFlight = false;
    const saveItem = (): void => {
      if (!editable || itemInFlight || cardActionInFlight) return;
      const nextResult = sel.value as ChecklistItemResult;
      const nextComment = comment.value.trim();
      if (nextResult === savedResult && nextComment === savedComment) return;
      itemInFlight = true;
      sel.disabled = true;
      comment.disabled = true;
      void updateControlChecklistItem(deps.companyId, c.id, item.id, {
        result: nextResult,
        comment: nextComment || null,
      })
        .then(() => {
          savedResult = nextResult;
          savedComment = nextComment;
          return refreshSafely(deps.refreshChecklists, () =>
            setStatus(deps.statusEl, refreshFailedNotice(), 'ok'),
          );
        })
        .catch((err: unknown) => {
          sel.value = savedResult;
          comment.value = savedComment;
          setStatus(
            deps.statusEl,
            err instanceof ApiError
              ? err.message
              : t('Klarte ikke å lagre punktet.', 'Could not save checklist item.'),
          );
        })
        .finally(() => {
          itemInFlight = false;
          sel.disabled = !editable;
          comment.disabled = !editable;
        });
    };
    sel.addEventListener('change', saveItem);
    comment.addEventListener('blur', saveItem);
    row.append(prompt, sel, comment);
    card.appendChild(row);
  }

  if (editable) {
    const bar = document.createElement('div');
    bar.className = 'chk-sign-bar';
    const signer = document.createElement('input');
    signer.type = 'text';
    signer.maxLength = 160;
    signer.placeholder = t('Navn på den som signerer', 'Name of signer');
    const signBtn = document.createElement('button');
    signBtn.type = 'button';
    signBtn.className = 'btn btn-primary btn-small';
    signBtn.textContent = t('Signer kontrollskjema', 'Sign checklist');
    signBtn.disabled = !summary.canSign;
    signBtnEl = signBtn;
    signBtn.addEventListener('click', () => {
      if (cardActionInFlight || !deps.mayWrite()) return;
      const name = signer.value.trim();
      if (!name) {
        setStatus(
          deps.statusEl,
          t('Skriv inn navn på den som signerer.', 'Enter the name of the signer.'),
        );
        return;
      }
      setCardBusy(true);
      void signControlChecklist(deps.companyId, c.id, {
        signed_by_name: name,
        status: summary.avvik > 0 ? 'avvik_lukket' : 'godkjent',
      })
        .then(() =>
          refreshAfterWrite(
            deps.refreshChecklists,
            deps.statusEl,
            t('Kontrollskjemaet er signert.', 'Checklist signed.'),
          ),
        )
        .catch((err: unknown) => {
          setCardBusy(false);
          setStatus(
            deps.statusEl,
            err instanceof ApiError
              ? err.message
              : t('Klarte ikke å signere skjemaet.', 'Could not sign the checklist.'),
          );
        });
    });
    bar.append(signer, signBtn);
    card.appendChild(bar);
  }

  return card;
}

export interface ContractRowDeps {
  companyId: number;
  mayWrite: () => boolean;
  statusEl: HTMLElement;
  refreshContracts: () => Promise<void>;
  attachDocumentsToggle: (
    contract: CompanyContract,
    cell: HTMLTableCellElement,
    row: HTMLTableRowElement,
  ) => () => void;
  onDeleted: (contractId: number) => void;
}

export function renderContractRow(
  c: CompanyContract,
  deps: ContractRowDeps,
): { row: HTMLTableRowElement; reopenDocuments: () => void } {
  const tr = document.createElement('tr');
  const period = c.end_date
    ? `${isoDate(c.start_date)} – ${isoDate(c.end_date)}`
    : t(`Fra ${isoDate(c.start_date)} (løpende)`, `From ${isoDate(c.start_date)} (ongoing)`);
  const cols = [
    c.title,
    c.counterparty_name,
    translateText(CONTRACT_KIND_LABELS[c.contract_kind] ?? c.contract_kind),
    period,
    c.annual_value_nok !== null ? kroner(c.annual_value_nok) : '-',
    translateText(CONTRACT_STATUS_LABELS[c.status] ?? c.status),
  ];
  cols.forEach((val, idx) => {
    const td = document.createElement('td');
    if (idx === 0 || idx === 1) td.setAttribute('data-no-translate', '');
    if (idx === 4) td.className = 'num';
    td.textContent = val;
    tr.appendChild(td);
  });

  const tdAct = document.createElement('td');
  const reopenDocuments = deps.attachDocumentsToggle(c, tdAct, tr);
  if (deps.mayWrite()) {
    let rowActionInFlight = false;
    const rowBtns: HTMLButtonElement[] = [];
    const setRowBusy = (busy: boolean): void => {
      rowActionInFlight = busy;
      for (const b of rowBtns) b.disabled = busy;
    };
    if (c.status === 'aktiv') {
      const term = document.createElement('button');
      term.type = 'button';
      term.className = 'btn btn-ghost btn-small';
      term.textContent = t('Marker oppsagt', 'Mark terminated');
      rowBtns.push(term);
      term.addEventListener('click', () => {
        if (rowActionInFlight || !deps.mayWrite()) return;
        setRowBusy(true);
        void updateContract(deps.companyId, c.id, { status: 'oppsagt' })
          .then(() =>
            refreshAfterWrite(
              deps.refreshContracts,
              deps.statusEl,
              t('Avtalen er markert som oppsagt.', 'Contract marked as terminated.'),
            ),
          )
          .catch((err: unknown) => {
            setRowBusy(false);
            setStatus(deps.statusEl, err instanceof ApiError ? err.message : t('Klarte ikke å oppdatere avtalen.', 'Could not update contract.'));
          });
      });
      tdAct.append(term, ' ');
    }
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'btn btn-ghost btn-small';
    del.textContent = t('Slett', 'Delete');
    rowBtns.push(del);
    del.addEventListener('click', () => {
      if (rowActionInFlight || !deps.mayWrite()) return;
      if (!window.confirm(t(`Slette avtalen «${c.title}»?`, `Delete contract "${c.title}"?`))) return;
      setRowBusy(true);
      void deleteContract(deps.companyId, c.id)
        .then(() => {
          deps.onDeleted(c.id);
          return refreshAfterWrite(deps.refreshContracts, deps.statusEl, t('Avtalen er slettet.', 'Contract deleted.'));
        })
        .catch((err: unknown) => {
          setRowBusy(false);
          setStatus(deps.statusEl, err instanceof ApiError ? err.message : t('Klarte ikke å slette avtalen.', 'Could not delete contract.'));
        });
    });
    tdAct.appendChild(del);
  }
  tr.appendChild(tdAct);
  return { row: tr, reopenDocuments };
}

export interface LeaseRowDeps {
  companyId: number;
  mayWrite: () => boolean;
  statusEl: HTMLElement;
  refreshLeases: () => Promise<void>;
  onOpenKpi: (lease: PropertyLease) => void;
}

export function renderLeaseRow(ls: PropertyLease, deps: LeaseRowDeps): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const cols = [
    `${ls.property_name} – ${ls.unit_label}`,
    ls.tenant_name,
    kroner(ls.monthly_rent_nok),
    kroner(ls.monthly_shared_cost_nok),
    ls.vat_applicable ? t('25 % (frivillig reg.)', '25% (voluntary reg.)') : t('Unntatt', 'Exempt'),
    formatDecimalDisplay(ls.cpi_base_index),
  ];
  cols.forEach((val, idx) => {
    const td = document.createElement('td');
    if (idx === 0 || idx === 1) td.setAttribute('data-no-translate', '');
    if (idx === 2 || idx === 3 || idx === 5) td.className = 'num';
    td.textContent = val;
    tr.appendChild(td);
  });
  const tdAct = document.createElement('td');
  if (deps.mayWrite()) {
    const kpiBtn = document.createElement('button');
    kpiBtn.type = 'button';
    kpiBtn.className = 'btn btn-ghost btn-small';
    kpiBtn.textContent = t('KPI-juster', 'CPI adjust');
    kpiBtn.addEventListener('click', () => {
      if (!deps.mayWrite()) return;
      deps.onOpenKpi(ls);
    });
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'btn btn-ghost btn-small';
    del.textContent = t('Slett', 'Delete');
    del.addEventListener('click', () => {
      if (!deps.mayWrite()) return;
      const msg = t(`Slette leieforholdet ${ls.property_name} – ${ls.unit_label}?`, `Delete lease ${ls.property_name} – ${ls.unit_label}?`);
      if (!window.confirm(msg)) return;
      del.disabled = true;
      void deletePropertyLease(deps.companyId, ls.id)
        .then(() => refreshAfterWrite(deps.refreshLeases, deps.statusEl, t('Leieforholdet er slettet.', 'Lease deleted.')))
        .catch((err: unknown) => {
          del.disabled = false;
          setStatus(deps.statusEl, err instanceof ApiError ? err.message : t('Klarte ikke å slette leieforholdet.', 'Could not delete lease.'));
        });
    });
    tdAct.append(kpiBtn, ' ', del);
  }
  tr.appendChild(tdAct);
  return tr;
}
