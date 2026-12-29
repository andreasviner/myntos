import {
  bookSmartBankLines,
  reconcileInternalTransfer,
  type BankLine,
  type BankLineKiProposal,
} from '../api';
import {
  bankAccountKindOf,
  effectiveLedgerAccountNumber,
  formatAccountReference,
} from '../bank_account_kinds';
import { setStatus } from '../dom';
import { isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import {
  lockLineAction,
  mayWrite,
  message,
  node,
  unlockLineAction,
  type BankPageContext,
} from './state';
import { compactBankAccountLabel, shortTransferAccountName } from './triage_logic';

/** Subtle bank-account badge on a row when the company holds 2+ bank accounts. */
export function bankAccountPill(ctx: BankPageContext, line: BankLine): HTMLSpanElement | null {
  const accounts = ctx.company?.bank_accounts ?? [];
  if (accounts.length <= 1) return null;
  const acct = accounts.find((item) => item.id === line.bank_account_id);
  if (!acct) return null;
  const pill = node('span', compactBankAccountLabel(acct), 'bank-acct-pill');
  const gl = effectiveLedgerAccountNumber(acct);
  const formatted = formatAccountReference(acct.account, bankAccountKindOf(acct));
  pill.title = `${formatted} · ${t(`konto ${gl}`, `account ${gl}`)}`;
  return pill;
}

/** Inline card for a detected internal transfer pair between two own bank accounts. */
export function internalTransferRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const transfer = line.internal_transfer_suggestion ?? null;
  if (transfer === null) return null;
  const box = node('div', undefined, 'transfer-proposal');
  const info = node('div', undefined, 'suggestion-body');

  const fromName = shortTransferAccountName(transfer.from_account_label, transfer.from_account);
  const toName = shortTransferAccountName(transfer.to_account_label, transfer.to_account);
  const head = node('div', undefined, 'proposal-head');
  head.append(
    node('span', t('Intern overføring', 'Internal transfer'), 'transfer-badge'),
    node('strong', t(`${fromName} til ${toName}`, `${fromName} to ${toName}`)),
  );

  const metaParts: string[] = [];
  if (transfer.same_ledger_account) {
    metaParts.push(
      t(
        `Begge på konto ${transfer.from_ledger_account} · ingen endring i hovedboken`,
        `Both on account ${transfer.from_ledger_account} · no general ledger entry needed`,
      ),
    );
  } else {
    metaParts.push(
      t(
        `Føres fra ${transfer.from_ledger_account} til ${transfer.to_ledger_account} uten mva`,
        `Posts from ${transfer.from_ledger_account} to ${transfer.to_ledger_account} without VAT`,
      ),
    );
  }
  const counterpartSign = line.direction === 'ut' ? '+' : '−';
  metaParts.push(
    t(
      `Matcher ${counterpartSign}${kroner(transfer.amount)} (${isoDate(transfer.paired_booking_date)})`,
      `Matches ${counterpartSign}${kroner(transfer.amount)} (${isoDate(transfer.paired_booking_date)})`,
    ),
  );
  info.append(head, node('div', metaParts.join(' · '), 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const btn = node(
      'button',
      t('Avstem overføring', 'Reconcile transfer'),
      'btn btn-primary btn-tiny',
    );
    btn.type = 'button';
    btn.addEventListener('click', () => {
      const lockIds = [transfer.from_line_id, transfer.to_line_id];
      if (btn.disabled || !lockLineAction(ctx, lockIds)) return;
      const companyId = ctx.company.id;
      btn.disabled = true;
      btn.textContent = t('Avstemmer …', 'Reconciling …');
      setStatus(ctx.linesStatus, '');
      reconcileInternalTransfer(companyId, {
        from_line_id: transfer.from_line_id,
        to_line_id: transfer.to_line_id,
      })
        .then(async (res) => {
          if (ctx.company?.id !== companyId) return;
          setStatus(
            ctx.linesStatus,
            res.voucher_no
              ? t(
                  `Avstemte intern overføring som bilag ${res.voucher_no} (2 linjer).`,
                  `Reconciled internal transfer as voucher ${res.voucher_no} (2 lines).`,
                )
              : t(
                  'Avstemte intern overføring mellom egne kontoer (2 linjer).',
                  'Reconciled internal transfer between own accounts (2 lines).',
                ),
            'ok',
          );
          await ctx.actions.refreshLines({ preserveStatus: true });
        })
        .catch((error: unknown) => {
          if (ctx.company?.id !== companyId) return;
          btn.disabled = false;
          btn.textContent = t('Avstem overføring', 'Reconcile transfer');
          setStatus(
            ctx.linesStatus,
            message(
              error,
              t('Vi fikk ikke avstemt overføringen.', 'Could not reconcile the transfer.'),
            ),
          );
        })
        .finally(() => {
          unlockLineAction(ctx, lockIds);
        });
    });
    box.append(btn);
  }

  return box;
}

/** Inline card for a built-in deterministic bank fee or bank interest suggestion. */
export function smartSuggestionRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const smart = line.smart_suggestion ?? null;
  if (smart === null) return null;
  const box = node('div', undefined, 'smart-proposal');
  const info = node('div', undefined, 'suggestion-body');

  const badgeText =
    smart.kind === 'bankgebyr'
      ? t('Bankgebyr', 'Bank fee')
      : smart.kind === 'renteinntekt'
        ? t('Renteinntekt', 'Interest income')
        : t('Rentekostnad', 'Interest expense');
  const head = node('div', undefined, 'proposal-head');
  head.append(
    node('span', badgeText, 'smart-badge'),
    node('strong', translateText(smart.type_label)),
    document.createTextNode(
      ` · ${t(`mva-kode ${smart.tax_code}`, `VAT code ${smart.tax_code}`)}`,
    ),
  );
  info.append(head, node('div', translateText(smart.reason), 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const btn = node('button', t('Bokfør', 'Post'), 'btn btn-primary btn-tiny');
    btn.type = 'button';
    btn.addEventListener('click', () => {
      if (btn.disabled || !lockLineAction(ctx, [line.id])) return;
      const companyId = ctx.company.id;
      btn.disabled = true;
      btn.textContent = t('Bokfører …', 'Posting …');
      setStatus(ctx.linesStatus, '');
      bookSmartBankLines(companyId, [line.id], false)
        .then(async () => {
          if (ctx.company?.id !== companyId) return;
          setStatus(
            ctx.linesStatus,
            t('Bokførte og avstemte banklinjen.', 'Posted and reconciled the bank line.'),
            'ok',
          );
          await ctx.actions.refreshLines({ preserveStatus: true });
        })
        .catch((error: unknown) => {
          if (ctx.company?.id !== companyId) return;
          btn.disabled = false;
          btn.textContent = t('Bokfør', 'Post');
          setStatus(
            ctx.linesStatus,
            message(error, t('Vi fikk ikke bokført banklinjen.', 'Could not post the bank line.')),
          );
        })
        .finally(() => {
          unlockLineAction(ctx, [line.id]);
        });
    });
    box.append(btn);
  }

  return box;
}

/** Quiet advisory note when a card purchase and refund cancel on the same bank account. */
export function refundHintRow(line: BankLine): HTMLElement | null {
  const hint = line.refund_hint ?? null;
  if (hint === null) return null;
  const text =
    hint.role === 'refusjon'
      ? t(
          `Mulig refusjon av kjøp ${isoDate(hint.paired_booking_date)} (−${kroner(line.amount)})`,
          `Possible refund of purchase on ${isoDate(hint.paired_booking_date)} (−${kroner(line.amount)})`,
        )
      : t(
          `Mulig refundert ${isoDate(hint.paired_booking_date)} (+${kroner(line.amount)})`,
          `Possibly refunded on ${isoDate(hint.paired_booking_date)} (+${kroner(line.amount)})`,
        );
  return node('div', text, 'muted line-meta refund-hint-note');
}

/** Inline card showing an on-demand KI triage suggestion for an unexplained bank line. */
export function kiProposalRow(
  ctx: BankPageContext,
  line: BankLine,
  onApply: (proposal: BankLineKiProposal) => void,
): HTMLElement | null {
  const proposal = ctx.kiProposals.get(line.id);
  if (!proposal) return null;
  const box = node('div', undefined, 'ki-proposal-card');
  const info = node('div', undefined, 'suggestion-body');

  const head = node('div', undefined, 'proposal-head');
  head.append(node('span', t('KI-forslag', 'AI suggestion'), 'ki-badge'));
  if (proposal.type_label) {
    head.append(node('strong', translateText(proposal.type_label)));
  } else if (proposal.action === 'sjekk_faktura') {
    head.append(node('strong', t('Sjekk faktura eller bilag', 'Check invoice or voucher')));
  } else {
    head.append(node('strong', t('Trenger vurdering', 'Needs review')));
  }
  if (proposal.tax_code) {
    head.append(
      document.createTextNode(
        ` · ${t(`mva-kode ${proposal.tax_code}`, `VAT code ${proposal.tax_code}`)}`,
      ),
    );
  }
  if (proposal.needs_receipt) {
    head.append(node('span', t('Krever kvittering', 'Receipt required'), 'ki-receipt-pill'));
  } else {
    head.append(node('span', t('Uten vedlegg', 'No receipt needed'), 'ki-noreceipt-pill'));
  }

  info.append(head, node('div', proposal.explanation, 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const useBtn = node(
      'button',
      proposal.suggested_ehf_id !== null || proposal.suggested_mail_id !== null
        ? t('Åpne med forslag', 'Open with suggestion')
        : t('Bruk forslag', 'Apply suggestion'),
      'btn btn-soft btn-tiny',
    );
    useBtn.type = 'button';
    useBtn.addEventListener('click', () => onApply(proposal));
    box.append(useBtn);
  }

  return box;
}
