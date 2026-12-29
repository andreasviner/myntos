/**
 * Controller for the «Kontoavstemming» tab on `/betalinger/`:
 * - Multi-bank-account GL balance comparison table (with «Samlet under» shared-ledger grouping)
 * - Per-account GL account / currency mapping
 * - Many-to-one voucher split across multiple bank statement lines
 */

import { parseOreBigInt } from '../amount';
import {
  listBankLines,
  listUnmatchedBankVouchers,
  type BankLine,
  type Company,
  type LedgerAccount,
  type UnmatchedBankVoucher,
} from '../api';
import {
  getBankAccountReconciliation,
  splitVoucherAcrossBankLines,
  updateBankAccountGlMapping,
  type BalanceCheckStatus,
  type BankAccountBalanceComparison,
} from '../api_bank_payments';
import {
  createRequestSequence,
  refreshAfterWrite,
  refreshFailedNotice,
  refreshSafely,
} from '../async_guards';
import { sumDecimalStrings, type StatusBadge } from '../bank_payments';
import { formatLiveTimestamp } from '../betalinger_dates';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate, kontonummer, kroner } from '../format';
import { t } from '../i18n';
import { formatSharedLedgerSummary, groupSharedLedgerAccounts } from './gl_comparison';

const CURRENCIES = ['NOK', 'EUR', 'USD', 'GBP', 'SEK', 'DKK', 'CHF'];

export interface KontoavstemmingDeps {
  getCompany: () => Company | null;
  getChartAccounts: () => LedgerAccount[];
  getUnmatchedVouchers: () => UnmatchedBankVoucher[];
  setUnmatchedVouchers: (rows: UnmatchedBankVoucher[]) => void;
  getUnmatchedBankLines: () => BankLine[];
  setUnmatchedBankLines: (rows: BankLine[]) => void;
  mayWrite: () => boolean;
  mayManage: () => boolean;
  errorMessage: (error: unknown, fallback: string) => string;
  formatBatchAmount: (amount: string, currency?: string) => string;
  localizedDirection: (direction: string) => string;
  localizedReconciliationBadge: (status: BalanceCheckStatus) => StatusBadge;
  makeBadge: (label: string, tone: 'ok' | 'warn' | 'error' | 'neutral') => HTMLSpanElement;
}

export interface KontoavstemmingController {
  renderGlComparison: (rows: BankAccountBalanceComparison[]) => void;
  reloadGlComparison: () => Promise<void>;
  renderSplitVoucherHelper: () => void;
}

export function createKontoavstemmingController(
  deps: KontoavstemmingDeps,
): KontoavstemmingController {
  const glCompareSeq = createRequestSequence();
  const savingBankAccounts = new Set<number>();
  let isSplittingVoucher = false;
  function renderSharedSummary(rows: BankAccountBalanceComparison[]): void {
    const box = el<HTMLElement>('#gl-compare-shared-summary');
    const groups = groupSharedLedgerAccounts(rows);
    box.replaceChildren();
    show(box, groups.length > 0);
    if (groups.length === 0) return;

    for (const group of groups) {
      const card = document.createElement('div');
      card.className = 'gl-shared-group';

      const head = document.createElement('div');
      head.className = 'gl-shared-group-head';
      const title = document.createElement('strong');
      title.textContent = t(
        `Samlet under ${group.ledgerAccountNumber}`,
        `Combined under ${group.ledgerAccountNumber}`,
      );
      const badge = deps.localizedReconciliationBadge(group.status);
      head.append(title, deps.makeBadge(badge.label, badge.tone));

      const detail = document.createElement('p');
      detail.className = 'gl-shared-group-text';
      detail.textContent = formatSharedLedgerSummary(group);

      card.append(head, detail);
      box.append(card);
    }
  }

  function renderGlComparison(rows: BankAccountBalanceComparison[]): void {
    const tbody = el<HTMLTableSectionElement>('#gl-compare-body');
    tbody.replaceChildren();
    show(el<HTMLElement>('#gl-compare-empty'), rows.length === 0);
    show(el<HTMLElement>('#gl-compare-table'), rows.length > 0);

    const sharedGroups = groupSharedLedgerAccounts(rows);
    const sharedAccountIds = new Set(
      sharedGroups.flatMap((g) => g.accounts.map((a) => a.bank_account_id)),
    );

    const balanceAccounts = deps
      .getChartAccounts()
      .filter((a) => a.is_active && (a.account_type === 'eiendel' || a.account_type === 'gjeld'));

    for (const row of rows) {
      const tr = document.createElement('tr');
      const isShared = Boolean(row.shared_ledger_account) || sharedAccountIds.has(row.bank_account_id);

      const tdAcct = document.createElement('td');
      const strong = document.createElement('strong');
      strong.className = 'mono';
      strong.textContent = kontonummer(row.account);
      tdAcct.append(strong);
      if (row.label) {
        const sub = document.createElement('div');
        sub.className = 'muted small-note';
        sub.textContent = row.label;
        tdAcct.append(sub);
      }

      const tdCcy = document.createElement('td');
      tdCcy.textContent = row.currency;

      const tdGl = document.createElement('td');
      const glMain = document.createElement('div');
      glMain.textContent = row.ledger_account_description
        ? `${row.ledger_account_number} ${row.ledger_account_description}`
        : row.ledger_account_number;
      tdGl.append(glMain);
      if (isShared) {
        const sharedTag = document.createElement('div');
        sharedTag.className = 'muted small-note';
        sharedTag.textContent = t(
          `Samlet under ${row.ledger_account_number}`,
          `Combined under ${row.ledger_account_number}`,
        );
        tdGl.append(sharedTag);
      }

      const tdGlBal = document.createElement('td');
      tdGlBal.className = 'num';
      tdGlBal.textContent = kroner(row.gl_balance);
      if (isShared) {
        const sharedGlNote = document.createElement('div');
        sharedGlNote.className = 'muted small-note';
        sharedGlNote.textContent = t('Delt hovedbokskonto', 'Shared GL account');
        tdGlBal.append(sharedGlNote);
      }

      const tdBankBal = document.createElement('td');
      tdBankBal.className = 'num';
      if (row.statement_closing_balance !== null) {
        tdBankBal.textContent = kroner(row.statement_closing_balance);
        if (row.statement_date) {
          const d = document.createElement('div');
          d.className = 'muted small-note';
          d.textContent = isoDate(row.statement_date);
          tdBankBal.append(d);
        }
      } else {
        tdBankBal.textContent = '–';
      }

      const tdLiveBal = document.createElement('td');
      tdLiveBal.className = 'num';
      const liveCcy = (row.psd2_balance_currency || row.currency || 'NOK').toUpperCase();
      if (row.psd2_booked_balance !== null && row.psd2_booked_balance !== undefined) {
        const bookedEl = document.createElement('div');
        bookedEl.textContent = deps.formatBatchAmount(row.psd2_booked_balance, liveCcy);
        tdLiveBal.append(bookedEl);
        if (row.psd2_available_balance !== null && row.psd2_available_balance !== undefined) {
          const availEl = document.createElement('div');
          availEl.className = 'muted small-note';
          availEl.textContent = t(
            `Disp. ${deps.formatBatchAmount(row.psd2_available_balance, liveCcy)}`,
            `Avail. ${deps.formatBatchAmount(row.psd2_available_balance, liveCcy)}`,
          );
          tdLiveBal.append(availEl);
        }
        if (row.psd2_balance_fetched_at) {
          const fetchedEl = document.createElement('div');
          fetchedEl.className = 'muted small-note';
          fetchedEl.textContent = t(
            `Hentet ${formatLiveTimestamp(row.psd2_balance_fetched_at)}`,
            `Fetched ${formatLiveTimestamp(row.psd2_balance_fetched_at)}`,
          );
          tdLiveBal.append(fetchedEl);
        }
      } else if (row.psd2_available_balance !== null && row.psd2_available_balance !== undefined) {
        const availEl = document.createElement('div');
        availEl.textContent = t(
          `Disp. ${deps.formatBatchAmount(row.psd2_available_balance, liveCcy)}`,
          `Avail. ${deps.formatBatchAmount(row.psd2_available_balance, liveCcy)}`,
        );
        tdLiveBal.append(availEl);
        if (row.psd2_balance_fetched_at) {
          const fetchedEl = document.createElement('div');
          fetchedEl.className = 'muted small-note';
          fetchedEl.textContent = t(
            `Hentet ${formatLiveTimestamp(row.psd2_balance_fetched_at)}`,
            `Fetched ${formatLiveTimestamp(row.psd2_balance_fetched_at)}`,
          );
          tdLiveBal.append(fetchedEl);
        }
      } else if (row.connected_account_id !== null && row.connected_account_id !== undefined) {
        const connEl = document.createElement('span');
        connEl.className = 'muted small-note';
        connEl.textContent = t('Tilkoblet', 'Connected');
        tdLiveBal.append(connEl);
      } else {
        tdLiveBal.textContent = '–';
      }

      const tdDiff = document.createElement('td');
      tdDiff.className = 'num';
      if (row.difference !== null) {
        tdDiff.textContent = kroner(row.difference);
        if (isShared) {
          const sharedDiffNote = document.createElement('div');
          sharedDiffNote.className = 'muted small-note';
          sharedDiffNote.textContent = t(
            `Samlet under ${row.ledger_account_number}`,
            `Combined under ${row.ledger_account_number}`,
          );
          tdDiff.append(sharedDiffNote);
        }
      } else if (isShared) {
        const sharedOnly = document.createElement('span');
        sharedOnly.className = 'muted small-note';
        sharedOnly.textContent = t(
          `Samlet under ${row.ledger_account_number}`,
          `Combined under ${row.ledger_account_number}`,
        );
        tdDiff.append(sharedOnly);
      } else {
        tdDiff.textContent = '–';
      }
      if (row.live_gl_difference !== null && row.live_gl_difference !== undefined) {
        const liveDiffEl = document.createElement('div');
        const isZeroLive = parseOreBigInt(row.live_gl_difference) === 0n;
        liveDiffEl.className = `small-note ${isZeroLive ? 'psd2-live-diff-ok' : 'psd2-live-diff-warn'}`;
        liveDiffEl.textContent = `Live PSD2: ${kroner(row.live_gl_difference)}`;
        tdDiff.append(liveDiffEl);
      }

      const tdUnmatched = document.createElement('td');
      tdUnmatched.className = 'num';
      tdUnmatched.textContent = String(row.unmatched_line_count);

      const tdStatus = document.createElement('td');
      const badge = deps.localizedReconciliationBadge(row.status);
      tdStatus.append(deps.makeBadge(badge.label, badge.tone));

      const tdMap = document.createElement('td');
      if (deps.mayManage()) {
        const wrap = document.createElement('div');
        wrap.className = 'map-inline';

        const glSelect = document.createElement('select');
        glSelect.setAttribute(
          'aria-label',
          t(`Hovedbokskonto for ${row.account}`, `General ledger account for ${row.account}`),
        );
        for (const acc of balanceAccounts) {
          const opt = document.createElement('option');
          opt.value = acc.number;
          opt.textContent = `${acc.number} ${acc.description}`;
          if (acc.number === row.ledger_account_number) opt.selected = true;
          glSelect.append(opt);
        }
        if (!balanceAccounts.some((a) => a.number === row.ledger_account_number)) {
          const opt = document.createElement('option');
          opt.value = row.ledger_account_number;
          opt.textContent = row.ledger_account_number;
          opt.selected = true;
          glSelect.append(opt);
        }

        const ccySelect = document.createElement('select');
        ccySelect.setAttribute(
          'aria-label',
          t(`Valuta for ${row.account}`, `Currency for ${row.account}`),
        );
        for (const code of CURRENCIES) {
          const opt = document.createElement('option');
          opt.value = code;
          opt.textContent = code;
          if (code === row.currency) opt.selected = true;
          ccySelect.append(opt);
        }
        if (row.currency && !CURRENCIES.includes(row.currency)) {
          const opt = document.createElement('option');
          opt.value = row.currency;
          opt.textContent = row.currency;
          opt.selected = true;
          ccySelect.append(opt);
        }

        const saveBtn = document.createElement('button');
        saveBtn.type = 'button';
        saveBtn.className = 'btn btn-ghost btn-small';
        saveBtn.textContent = t('Lagre kobling', 'Save mapping');
        saveBtn.addEventListener('click', async () => {
          const company = deps.getCompany();
          if (company === null || !deps.mayManage() || savingBankAccounts.has(row.bank_account_id)) {
            return;
          }
          const st = el<HTMLElement>('#gl-compare-status');
          clearStatus(st);
          savingBankAccounts.add(row.bank_account_id);
          saveBtn.disabled = true;
          saveBtn.textContent = t('Lagrer …', 'Saving …');
          try {
            await updateBankAccountGlMapping(company.id, row.bank_account_id, {
              ledger_account_number: glSelect.value,
              currency: ccySelect.value,
            });
            await refreshAfterWrite(
              reloadGlComparison,
              st,
              t(
                `Oppdaterte kobling for ${kontonummer(row.account)} til konto ${glSelect.value} (${ccySelect.value}).`,
                `Updated mapping for ${kontonummer(row.account)} to account ${glSelect.value} (${ccySelect.value}).`,
              ),
            );
          } catch (error) {
            setStatus(
              st,
              deps.errorMessage(
                error,
                t('Fikk ikke lagret koblingen.', 'Could not save the mapping.'),
              ),
            );
          } finally {
            savingBankAccounts.delete(row.bank_account_id);
            saveBtn.disabled = false;
            saveBtn.textContent = t('Lagre kobling', 'Save mapping');
          }
        });

        wrap.append(glSelect, ccySelect, saveBtn);
        tdMap.append(wrap);
      } else {
        tdMap.textContent = '–';
      }

      tr.append(
        tdAcct,
        tdCcy,
        tdGl,
        tdGlBal,
        tdBankBal,
        tdLiveBal,
        tdDiff,
        tdUnmatched,
        tdStatus,
        tdMap,
      );
      tbody.append(tr);
    }

    renderSharedSummary(rows);
  }

  async function reloadGlComparison(): Promise<void> {
    const company = deps.getCompany();
    if (company === null) return;
    const ticket = glCompareSeq.next();
    const cutoff = el<HTMLInputElement>('#gl-compare-date').value || undefined;
    const rows = await getBankAccountReconciliation(company.id, cutoff);
    if (!glCompareSeq.isCurrent(ticket)) return;
    renderGlComparison(rows);
  }

  el<HTMLInputElement>('#gl-compare-date').addEventListener('change', () => {
    void reloadGlComparison().catch((error) => {
      setStatus(
        el<HTMLElement>('#gl-compare-status'),
        deps.errorMessage(
          error,
          t(
            'Fikk ikke oppdatert kontoavstemmingen.',
            'Could not refresh the account reconciliation.',
          ),
        ),
      );
    });
  });

  function updateSplitTally(): void {
    const checked = Array.from(
      document.querySelectorAll<HTMLInputElement>('#split-lines-list input[type="checkbox"]:checked'),
    );
    const tally = el<HTMLElement>('#split-lines-tally');
    if (checked.length === 0) {
      show(tally, false);
      return;
    }
    const total = sumDecimalStrings(checked.map((c) => c.dataset.amount ?? '0.00'));
    tally.textContent = t(
      `${checked.length} valgte banklinjer: ${kroner(total)}`,
      checked.length === 1
        ? `1 selected bank line: ${kroner(total)}`
        : `${checked.length} selected bank lines: ${kroner(total)}`,
    );
    show(tally, true);
  }

  function renderSplitVoucherHelper(): void {
    const unmatchedVouchers = deps.getUnmatchedVouchers();
    const unmatchedBankLines = deps.getUnmatchedBankLines();
    const card = el<HTMLElement>('#split-voucher-card');
    show(card, deps.mayWrite() && unmatchedVouchers.length > 0 && unmatchedBankLines.length >= 2);
    if (card.hidden) return;

    const vSelect = el<HTMLSelectElement>('#split-voucher-select');
    vSelect.replaceChildren();
    for (const v of unmatchedVouchers) {
      const opt = document.createElement('option');
      opt.value = String(v.voucher_id);
      opt.textContent = `${v.voucher_no} · ${isoDate(v.occurred_on)} · ${deps.localizedDirection(v.direction)} ${kroner(v.amount)} · ${v.description}`;
      vSelect.append(opt);
    }

    const lBox = el<HTMLElement>('#split-lines-list');
    lBox.replaceChildren();
    for (const line of unmatchedBankLines) {
      const row = document.createElement('label');
      row.className = 'pick-row';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.value = String(line.id);
      cb.dataset.amount = line.amount;
      cb.addEventListener('change', updateSplitTally);
      const txt = document.createElement('span');
      txt.className = 'pick-text';
      txt.textContent = `${isoDate(line.booking_date)} · ${deps.localizedDirection(line.direction)} · ${line.counterparty_name ?? line.remittance ?? line.additional_info ?? t('Banklinje', 'Bank line')}`;
      const amt = document.createElement('span');
      amt.className = 'pick-amount';
      amt.textContent = kroner(line.amount);
      row.append(cb, txt, amt);
      lBox.append(row);
    }
    updateSplitTally();
  }

  el<HTMLFormElement>('#split-voucher-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    if (company === null || !deps.mayWrite() || isSplittingVoucher) return;
    const statusNode = el<HTMLElement>('#split-voucher-status');
    const btn = el<HTMLButtonElement>('#split-voucher-submit');
    clearStatus(statusNode);

    const voucherId = Number(el<HTMLSelectElement>('#split-voucher-select').value);
    const lineIds = Array.from(
      document.querySelectorAll<HTMLInputElement>('#split-lines-list input[type="checkbox"]:checked'),
    )
      .map((c) => Number(c.value))
      .filter((id) => Number.isInteger(id) && id > 0);

    if (!Number.isInteger(voucherId) || voucherId <= 0) {
      setStatus(
        statusNode,
        t('Velg et uavstemt bankbilag først.', 'Select an unreconciled bank voucher first.'),
      );
      return;
    }

    if (lineIds.length < 2) {
      setStatus(
        statusNode,
        t(
          'Velg minst to banklinjer som summerer til bilagsbeløpet.',
          'Select at least two bank lines that add up to the voucher amount.',
        ),
      );
      return;
    }
    isSplittingVoucher = true;
    btn.disabled = true;
    btn.textContent = t('Avstemmer …', 'Reconciling …');
    try {
      const res = await splitVoucherAcrossBankLines(company.id, {
        voucher_id: voucherId,
        line_ids: lineIds,
      });
      const splitMsg = t(
        `Bilag ${res.voucher_no} (${kroner(res.total_amount)}) er avstemt mot ${res.lines.length} banklinjer.`,
        `Voucher ${res.voucher_no} (${kroner(res.total_amount)}) has been reconciled against ${res.lines.length} bank lines.`,
      );
      const visibleStatus = (): HTMLElement =>
        el<HTMLElement>('#split-voucher-card').hidden
          ? el<HTMLElement>('#gl-compare-status')
          : statusNode;
      setStatus(statusNode, splitMsg, 'ok');
      await refreshSafely(
        async () => {
          const [nextVouchers, nextLines] = await Promise.all([
            listUnmatchedBankVouchers(company.id),
            listBankLines(company.id, 'uavstemt'),
          ]);
          deps.setUnmatchedVouchers(nextVouchers);
          deps.setUnmatchedBankLines(nextLines);
          renderSplitVoucherHelper();
          if (el<HTMLElement>('#split-voucher-card').hidden) {
            setStatus(el<HTMLElement>('#gl-compare-status'), splitMsg, 'ok');
          }
          await reloadGlComparison();
        },
        () => setStatus(visibleStatus(), refreshFailedNotice(splitMsg), 'ok'),
      );
    } catch (error) {
      setStatus(
        statusNode,
        deps.errorMessage(
          error,
          t(
            'Fikk ikke fordelt bilaget på banklinjene.',
            'Could not split the voucher across the bank lines.',
          ),
        ),
      );
    } finally {
      isSplittingVoucher = false;
      btn.disabled = false;
      btn.textContent = t('Avstem valgte linjer', 'Reconcile selected lines');
    }
  });

  return {
    renderGlComparison,
    reloadGlComparison,
    renderSplitVoucherHelper,
  };
}
