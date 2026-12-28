import { ApiError, UNKNOWN_STATEMENT_ACCOUNT, type BankLine } from '../api';
import {
  fetchConnectedAccountBalance,
  getConnectedAccountEntryDetails,
  listConnectedBankAccounts,
  syncAllOpenBankingAccounts,
  syncConnectedAccountTransactions,
  type ConnectedAccountEntryDetailsResponse,
  type ConnectedBankAccount,
} from '../api_bank_payments';
import { formatSingleAccountSyncSummary, formatSyncAllSummary } from '../bank_payments';
import { el, setStatus, show } from '../dom';
import { isoDate, kontonummer, kroner } from '../format';
import { t } from '../i18n';
import { describe, mayWrite, message, node, signed, type BankPageContext } from './state';

const PSD2_AUTO_FETCH_STALE_MINUTES = 15;
const PSD2_AUTO_FETCH_STALE_MS = PSD2_AUTO_FETCH_STALE_MINUTES * 60 * 1000;

export interface Psd2SyncController {
  openEntryDetailsDialog(line: BankLine): Promise<void>;
  refreshPsd2Accounts(allowAutoFetch?: boolean): Promise<void>;
}

export function createPsd2SyncController(ctx: BankPageContext): Psd2SyncController {
  const psd2SyncCard = el<HTMLElement>('#psd2-sync-card');
  const psd2SyncStatus = el<HTMLParagraphElement>('#psd2-sync-status');
  const psd2SyncList = el<HTMLUListElement>('#psd2-sync-list');
  const psd2SyncAllBtn = el<HTMLButtonElement>('#psd2-sync-all-btn');

  // --- Dialog 4: Utvidede bankdetaljer fra PSD2 (ZTL) ---------------------------------

  const entryDetailsDialog = el<HTMLDialogElement>('#bank-entry-details-dialog');
  const entryDetailsLineInfo = el<HTMLParagraphElement>('#entry-details-line-info');
  const entryDetailsLoading = el<HTMLDivElement>('#entry-details-loading');
  const entryDetailsStatus = el<HTMLParagraphElement>('#entry-details-status');
  const entryDetailsList = el<HTMLDListElement>('#entry-details-list');

  function formatBankObjectValue(value: unknown): string | null {
    if (value === null || value === undefined) return null;
    if (typeof value === 'string') {
      const trimmed = value.trim();
      return trimmed || null;
    }
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    if (Array.isArray(value)) {
      const parts = value
        .map((item) => formatBankObjectValue(item))
        .filter((item): item is string => Boolean(item));
      return parts.length > 0 ? parts.join(', ') : null;
    }
    if (typeof value === 'object') {
      const entries = Object.entries(value as Record<string, unknown>)
        .map(([k, v]) => {
          const formatted = formatBankObjectValue(v);
          return formatted ? `${k}: ${formatted}` : null;
        })
        .filter((item): item is string => Boolean(item));
      return entries.length > 0 ? entries.join(' · ') : null;
    }
    return null;
  }

  function appendDetailRow(list: HTMLDListElement, label: string, value: string | null): void {
    if (!value) return;
    list.append(node('dt', label), node('dd', value));
  }

  function renderEntryDetails(data: ConnectedAccountEntryDetailsResponse): void {
    entryDetailsList.replaceChildren();
    appendDetailRow(entryDetailsList, t('Transaksjons-ID', 'Transaction ID'), data.transaction_id);
    appendDetailRow(entryDetailsList, t('Status', 'Status'), data.status);
    appendDetailRow(entryDetailsList, t('Type', 'Type'), data.type);
    if (data.amount !== null) {
      const amtText =
        data.currency === 'NOK' ? kroner(data.amount) : `${data.currency} ${data.amount}`;
      appendDetailRow(entryDetailsList, t('Beløp', 'Amount'), amtText);
    }
    appendDetailRow(
      entryDetailsList,
      t('Bokføringsdato', 'Booking date'),
      data.booking_date ? isoDate(data.booking_date.slice(0, 10)) : null,
    );
    appendDetailRow(
      entryDetailsList,
      t('Valuteringsdato', 'Value date'),
      data.value_date ? isoDate(data.value_date.slice(0, 10)) : null,
    );
    appendDetailRow(entryDetailsList, t('End-to-End-ID', 'End-to-End ID'), data.end_to_end_id);
    appendDetailRow(
      entryDetailsList,
      t('Referanse / KID', 'Reference / KID'),
      data.remittance_reference,
    );
    if (data.remittance_unstructured.length > 0) {
      appendDetailRow(
        entryDetailsList,
        t('Melding fra banken', 'Message from bank'),
        data.remittance_unstructured.join(' · '),
      );
    }
    appendDetailRow(entryDetailsList, t('Formål', 'Purpose'), data.purpose_text);
    appendDetailRow(
      entryDetailsList,
      t('Mottaker', 'Recipient'),
      formatBankObjectValue(data.creditor),
    );
    appendDetailRow(entryDetailsList, t('Betaler', 'Payer'), formatBankObjectValue(data.debtor));

    const shownKeys = new Set([
      'id',
      'transactionId',
      'status',
      'type',
      'amount',
      'currency',
      'bookingDate',
      'valueDate',
      'purposeText',
      'remittanceReference',
      'remittanceUnstructured',
      'creditor',
      'debtor',
      'endToEndId',
    ]);
    for (const [key, rawVal] of Object.entries(data.details || {})) {
      if (shownKeys.has(key)) continue;
      appendDetailRow(entryDetailsList, key, formatBankObjectValue(rawVal));
    }
    show(entryDetailsList, entryDetailsList.childElementCount > 0);
  }

  async function openEntryDetailsDialog(line: BankLine): Promise<void> {
    if (!line.connected_account_id || !line.bank_reference) return;
    entryDetailsLineInfo.textContent = `${isoDate(line.booking_date)} · ${describe(line)} · ${signed(line)}`;
    entryDetailsList.replaceChildren();
    show(entryDetailsList, false);
    setStatus(entryDetailsStatus, '');
    show(entryDetailsLoading, true);
    entryDetailsDialog.showModal();
    try {
      const details = await getConnectedAccountEntryDetails(
        ctx.company.id,
        line.connected_account_id,
        line.bank_reference,
        mayWrite(ctx),
      );
      renderEntryDetails(details);
      if (entryDetailsList.childElementCount === 0) {
        setStatus(
          entryDetailsStatus,
          t(
            'Banken returnerte ingen ekstra detaljer for denne transaksjonen.',
            'The bank returned no additional details for this transaction.',
          ),
        );
      }
    } catch (error: unknown) {
      setStatus(
        entryDetailsStatus,
        message(
          error,
          t(
            'Vi fikk ikke hentet bankdetaljer for denne linjen.',
            'Could not load bank details for this line.',
          ),
        ),
      );
    } finally {
      show(entryDetailsLoading, false);
    }
  }

  el<HTMLButtonElement>('#entry-details-close').addEventListener('click', () =>
    entryDetailsDialog.close(),
  );
  el<HTMLButtonElement>('#entry-details-done').addEventListener('click', () =>
    entryDetailsDialog.close(),
  );

  psd2SyncAllBtn.addEventListener('click', async () => {
    psd2SyncAllBtn.disabled = true;
    psd2SyncAllBtn.textContent = t('Synkroniserer alle kontoer …', 'Syncing all accounts …');
    setStatus(psd2SyncStatus, '');
    try {
      const res = await syncAllOpenBankingAccounts(ctx.company.id, {});
      setStatus(
        psd2SyncStatus,
        formatSyncAllSummary(res, { includeKnown: true }),
        res.accounts_failed > 0 && res.accounts_synced === 0 ? 'error' : 'ok',
      );
      await Promise.all([
        ctx.actions.refreshLines(),
        ctx.actions.refreshStatements(),
        refreshPsd2Accounts(),
      ]);
    } catch (error: unknown) {
      setStatus(
        psd2SyncStatus,
        message(
          error,
          t(
            'Vi fikk ikke synkronisert kontoene fra banken.',
            'Could not sync accounts from the bank.',
          ),
        ),
      );
    } finally {
      psd2SyncAllBtn.disabled = false;
      psd2SyncAllBtn.textContent = t('Synkroniser alle kontoer', 'Sync all accounts');
    }
  });

  function formatAcctBalance(amount: string | null, currency: string): string {
    if (amount === null) return '–';
    if (currency === 'NOK') return kroner(amount);
    return `${amount} ${currency}`;
  }

  function renderPsd2Accounts(accounts: ConnectedBankAccount[]): void {
    psd2SyncList.replaceChildren();
    if (!mayWrite(ctx) || accounts.length === 0) {
      ctx.hasPsd2Accounts = false;
      show(psd2SyncAllBtn, false);
      show(psd2SyncCard, false);
      ctx.actions.syncImportDisclosureDefault();
      return;
    }
    ctx.hasPsd2Accounts = true;
    show(psd2SyncAllBtn, true);
    for (const acc of accounts) {
      const li = document.createElement('li');
      li.className = 'psd2-acct-row';

      const main = document.createElement('div');
      main.className = 'psd2-acct-main';
      const title = node(
        'strong',
        acc.name || acc.bban || acc.iban || acc.external_account_id,
        'psd2-acct-name',
      );
      const acctNum = acc.bban ? kontonummer(acc.bban) : acc.iban || acc.external_account_id;
      const metaParts = [`${acctNum} · ${acc.currency}`];
      if (acc.booked_balance !== null) {
        metaParts.push(
          t(
            `Bokført ${formatAcctBalance(acc.booked_balance, acc.currency)}`,
            `Booked ${formatAcctBalance(acc.booked_balance, acc.currency)}`,
          ),
        );
      }
      if (acc.available_balance !== null) {
        metaParts.push(
          t(
            `Disponibel ${formatAcctBalance(acc.available_balance, acc.currency)}`,
            `Available ${formatAcctBalance(acc.available_balance, acc.currency)}`,
          ),
        );
      }
      if (acc.last_synced_at) {
        metaParts.push(
          t(
            `Sist synkronisert ${isoDate(acc.last_synced_at.slice(0, 10))}`,
            `Last synced ${isoDate(acc.last_synced_at.slice(0, 10))}`,
          ),
        );
      }
      const meta = node('div', metaParts.join(' · '), 'muted psd2-acct-meta');
      main.append(title, meta);

      const actions = document.createElement('div');
      actions.className = 'psd2-acct-actions';

      const balBtn = node(
        'button',
        t('Oppdater saldo', 'Refresh balance'),
        'btn btn-ghost btn-tiny',
      );
      balBtn.type = 'button';
      balBtn.addEventListener('click', async () => {
        balBtn.disabled = true;
        setStatus(psd2SyncStatus, '');
        try {
          const bal = await fetchConnectedAccountBalance(ctx.company.id, acc.id);
          setStatus(
            psd2SyncStatus,
            t(
              `Saldo oppdatert: bokført ${formatAcctBalance(bal.booked_balance, bal.currency)}, disponibel ${formatAcctBalance(bal.available_balance, bal.currency)}.`,
              `Balance updated: booked ${formatAcctBalance(bal.booked_balance, bal.currency)}, available ${formatAcctBalance(bal.available_balance, bal.currency)}.`,
            ),
            'ok',
          );
          await refreshPsd2Accounts();
        } catch (error: unknown) {
          setStatus(
            psd2SyncStatus,
            message(
              error,
              t('Vi fikk ikke hentet saldo fra banken.', 'Could not fetch balance from the bank.'),
            ),
          );
        } finally {
          balBtn.disabled = false;
        }
      });

      const syncBtn = node(
        'button',
        t('Synkroniser fra bank (PSD2)', 'Sync from bank (PSD2)'),
        'btn btn-soft btn-tiny',
      );
      syncBtn.type = 'button';
      syncBtn.addEventListener('click', async () => {
        syncBtn.disabled = true;
        setStatus(psd2SyncStatus, '');
        try {
          const res = await syncConnectedAccountTransactions(ctx.company.id, acc.id, {});
          setStatus(psd2SyncStatus, formatSingleAccountSyncSummary(res), 'ok');
          await Promise.all([
            ctx.actions.refreshLines(),
            ctx.actions.refreshStatements(),
            refreshPsd2Accounts(),
          ]);
        } catch (error: unknown) {
          if (error instanceof ApiError && error.code === UNKNOWN_STATEMENT_ACCOUNT) {
            ctx.importDetails.open = true;
            el('#unknown-account-text').textContent = `${error.message}.`;
            show(el('#unknown-account'), true);
            return;
          }
          setStatus(
            psd2SyncStatus,
            message(
              error,
              t(
                'Vi fikk ikke synkronisert transaksjoner fra banken.',
                'Could not sync transactions from the bank.',
              ),
            ),
          );
        } finally {
          syncBtn.disabled = false;
        }
      });

      actions.append(balBtn, syncBtn);
      li.append(main, actions);
      psd2SyncList.append(li);
    }
    show(psd2SyncCard, true);
    ctx.actions.syncImportDisclosureDefault();
  }

  let psd2AutoFetchInFlight = false;

  function normaliseDigitsAccount(raw: string | null | undefined): string | null {
    if (!raw) return null;
    const digits = raw.replace(/\D/g, '');
    if (digits.length === 11) return digits;
    if (raw.toUpperCase().startsWith('NO') && digits.length === 13) return digits.slice(2);
    return null;
  }

  function hasStaleLinkedPsd2Account(accounts: ConnectedBankAccount[]): boolean {
    const knownAccountNumbers = new Set((ctx.company?.bank_accounts ?? []).map((ba) => ba.account));
    const nowMs = Date.now();
    return accounts.some((acc) => {
      if (acc.consent_status !== 'aktiv' && acc.consent_status !== 'utlop_snart') return false;
      const bban = normaliseDigitsAccount(acc.bban) ?? normaliseDigitsAccount(acc.iban);
      const isLinked =
        acc.company_bank_account_id !== null || (bban !== null && knownAccountNumbers.has(bban));
      if (!isLinked) return false;
      if (!acc.last_synced_at) return true;
      const parsed = Date.parse(acc.last_synced_at);
      return Number.isNaN(parsed) || nowMs - parsed >= PSD2_AUTO_FETCH_STALE_MS;
    });
  }

  async function maybeAutoFetchPsd2(accounts: ConnectedBankAccount[]): Promise<void> {
    if (!ctx.company || !mayWrite(ctx) || psd2AutoFetchInFlight) return;
    if (!hasStaleLinkedPsd2Account(accounts)) return;
    const storageKey = `myntos.psd2-auto-fetch:${ctx.company.id}`;
    try {
      const lastAttempt = Number(window.sessionStorage.getItem(storageKey) || '0');
      if (lastAttempt > 0 && Date.now() - lastAttempt < PSD2_AUTO_FETCH_STALE_MS) return;
      window.sessionStorage.setItem(storageKey, String(Date.now()));
    } catch {
      // Fortsett uten sessionStorage hvis nettleseren blokkerer lagring.
    }

    psd2AutoFetchInFlight = true;
    psd2SyncAllBtn.disabled = true;
    setStatus(
      psd2SyncStatus,
      t(
        'Henter oppdaterte kontoutskrifter automatisk fra banken (PSD2) …',
        'Automatically fetching updated statements from the bank (PSD2) …',
      ),
    );
    try {
      const res = await syncAllOpenBankingAccounts(ctx.company.id, {
        only_if_stale_minutes: PSD2_AUTO_FETCH_STALE_MINUTES,
      });
      if (res.accounts_synced > 0) {
        setStatus(psd2SyncStatus, formatSyncAllSummary(res, { includeKnown: true }), 'ok');
        await Promise.all([
          ctx.actions.refreshLines(),
          ctx.actions.refreshStatements(),
          refreshPsd2Accounts(false),
        ]);
      } else {
        setStatus(psd2SyncStatus, '');
      }
    } catch {
      // Stille feilhåndtering: manuell synk og filimport skal alltid fungere uavhengig av PSD2.
      setStatus(psd2SyncStatus, '');
    } finally {
      psd2AutoFetchInFlight = false;
      psd2SyncAllBtn.disabled = false;
    }
  }

  async function refreshPsd2Accounts(allowAutoFetch = false): Promise<void> {
    if (!mayWrite(ctx)) {
      show(psd2SyncCard, false);
      return;
    }
    try {
      const accounts = await listConnectedBankAccounts(ctx.company.id, false);
      renderPsd2Accounts(accounts);
      if (allowAutoFetch && accounts.length > 0) {
        void maybeAutoFetchPsd2(accounts);
      }
    } catch {
      // PSD2 kan være utilgjengelig uten at manuell camt.053/CSV-import skal påvirkes.
      show(psd2SyncCard, false);
    }
  }

  return {
    openEntryDetailsDialog,
    refreshPsd2Accounts,
  };
}
