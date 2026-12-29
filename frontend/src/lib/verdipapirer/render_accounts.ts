/**
 * Rendering and form wiring for the 1960 brokerage / foreign bank accounts card,
 * inter-account transfers (`1920 <-> 1960`), quick 1960 account creation, and
 * GL-vs-register reconciliation on `/verdipapirer/`.
 */
import {
  addBankAccount,
  ApiError,
  postAccountTransfer,
  type BankAccountKind,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { BANK_ACCOUNT_KIND_SHORT } from '../bank_account_kinds';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { oreToDecimalString, parseApiDecimalToOre, parseDecimalToOre } from '../verdipapirer';
import {
  cell,
  glAccountHref,
  markNoTranslate,
  populatePaymentAccountSelect,
  verdVoucherHref,
  type VerdipapirContext,
} from './state';

function accountKindBadge(kind: BankAccountKind): string {
  switch (kind) {
    case 'aksjemegler':
      return t('Aksjemegler (1960)', 'Brokerage (1960)');
    case 'utenlandsk_bank':
      return t('Utenlandsk bank (1960)', 'Foreign bank (1960)');
    case 'annet':
      return t('Annen konto (1960)', 'Other account (1960)');
    default:
      return t(BANK_ACCOUNT_KIND_SHORT.norsk_bank, 'Norwegian bank');
  }
}

function updateTransferPreview(): void {
  const box = el('#transfer-preview');
  const fromSelect = el<HTMLSelectElement>('#tr-from');
  const toSelect = el<HTMLSelectElement>('#tr-to');
  const amountOre = parseDecimalToOre(el<HTMLInputElement>('#tr-amount').value);
  const feeOre = parseDecimalToOre(el<HTMLInputElement>('#tr-fee').value);
  const fromCode = fromSelect.value;
  const toCode = toSelect.value;

  if (
    !fromCode ||
    !toCode ||
    fromCode === toCode ||
    amountOre === null ||
    feeOre === null ||
    amountOre <= 0n ||
    feeOre < 0n
  ) {
    show(box, false);
    return;
  }

  const totalOut = amountOre + feeOre;
  const parts = [
    t(
      `Debet ${toCode}: ${kroner(oreToDecimalString(amountOre))}`,
      `Debit ${toCode}: ${kroner(oreToDecimalString(amountOre))}`,
    ),
  ];
  if (feeOre > 0n) {
    parts.push(
      t(
        `Debet 7770 (gebyr): ${kroner(oreToDecimalString(feeOre))}`,
        `Debit 7770 (fee): ${kroner(oreToDecimalString(feeOre))}`,
      ),
    );
  }
  parts.push(
    t(
      `Kredit ${fromCode}: ${kroner(oreToDecimalString(totalOut))}`,
      `Credit ${fromCode}: ${kroner(oreToDecimalString(totalOut))}`,
    ),
  );
  box.textContent = parts.join(' · ');
  show(box, true);
}

export function renderAccountsSection(ctx: VerdipapirContext): void {
  const overview = ctx.overview;
  const accounts = overview?.broker_accounts ?? [];
  const transfers = overview?.recent_transfers ?? [];
  const tbody = el<HTMLTableSectionElement>('#accounts-body');

  el('#accounts-as-of').textContent = overview ? isoDate(overview.as_of) : String(ctx.year);

  tbody.replaceChildren(
    ...accounts.map((acc) => {
      const tr = document.createElement('tr');
      const codeTd = document.createElement('td');
      const codePill = document.createElement('a');
      codePill.className = 'konto-pill';
      codePill.href = glAccountHref(acc.ledger_account_number, ctx.year);
      codePill.textContent = acc.ledger_account_number;
      codePill.title = t(
        `Vis bilag på konto ${acc.ledger_account_number}`,
        `View vouchers on account ${acc.ledger_account_number}`,
      );
      codeTd.append(codePill);

      const labelTd = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = acc.label;
      markNoTranslate(strong);
      labelTd.append(strong);
      if (acc.account) {
        const sub = document.createElement('div');
        sub.className = 'muted small-sub';
        sub.textContent = acc.account;
        markNoTranslate(sub);
        labelTd.append(sub);
      }

      const kindTd = document.createElement('td');
      const pill = document.createElement('span');
      pill.className =
        acc.account_kind === 'norsk_bank' ? 'pill pill-muted' : 'pill pill-accent';
      pill.textContent = accountKindBadge(acc.account_kind);
      kindTd.append(pill);

      tr.append(
        codeTd,
        labelTd,
        kindTd,
        cell(acc.currency || 'NOK'),
        cell(kroner(acc.gl_balance), 'num'),
      );
      return tr;
    }),
  );

  const hasBrokerOrForeign = accounts.some((a) => a.account_kind !== 'norsk_bank');
  show(el('#broker-intro-tip'), !hasBrokerOrForeign);
  show(el('#transfer-details'), ctx.mayWrite() && accounts.length >= 2);
  show(el('#add-broker-details'), ctx.mayManageOrg());

  const fromSelect = el<HTMLSelectElement>('#tr-from');
  const toSelect = el<HTMLSelectElement>('#tr-to');
  const domestic = accounts.find((a) => a.account_kind === 'norsk_bank');
  const broker = accounts.find((a) => a.account_kind !== 'norsk_bank');
  populatePaymentAccountSelect(fromSelect, accounts, {
    preferred: fromSelect.value || domestic?.ledger_account_number || null,
  });
  populatePaymentAccountSelect(toSelect, accounts, {
    preferred:
      toSelect.value && toSelect.value !== fromSelect.value
        ? toSelect.value
        : broker?.ledger_account_number ?? null,
    preferNonDomestic: true,
  });
  if (fromSelect.value === toSelect.value && accounts.length >= 2) {
    const alt = accounts.find((a) => a.ledger_account_number !== fromSelect.value);
    if (alt) toSelect.value = alt.ledger_account_number;
  }
  updateTransferPreview();

  const secBrokerSelect = el<HTMLSelectElement>('#sec-broker');
  populatePaymentAccountSelect(secBrokerSelect, accounts, {
    includeBlankLabel: t('Ingen fast (velges ved føring)', 'None fixed (chosen on booking)'),
    preferNonDomestic: true,
  });

  // Recent inter-account transfers
  const transferDetails = el<HTMLDetailsElement>('#recent-transfers-details');
  show(transferDetails, transfers.length > 0);
  const transferBody = el<HTMLTableSectionElement>('#recent-transfers-body');
  const writable = ctx.mayWrite();
  el('#recent-transfers-count').textContent = String(transfers.length);
  transferBody.replaceChildren(
    ...transfers.map((item) => {
      const tr = document.createElement('tr');
      if (item.reversed) tr.className = 'row-reversed';

      const voucherTd = document.createElement('td');
      const vLink = document.createElement('a');
      vLink.href = verdVoucherHref(item.voucher_no, item.occurred_on);
      vLink.className = 'voucher-link';
      vLink.textContent = item.voucher_no;
      voucherTd.append(vLink);
      if (item.reversed) {
        const rev = document.createElement('span');
        rev.className = 'pill pill-muted rev-badge';
        rev.textContent = item.reversal_voucher_no
          ? t(`Reversert (${item.reversal_voucher_no})`, `Reversed (${item.reversal_voucher_no})`)
          : t('Reversert', 'Reversed');
        voucherTd.append(' ', rev);
      }

      const routeText = `${item.from_account} → ${item.to_account}`;
      const feeOre = parseApiDecimalToOre(item.fee_amount) ?? 0n;
      const amountText =
        feeOre > 0n
          ? `${kroner(item.amount)} (+ ${kroner(item.fee_amount)})`
          : kroner(item.amount);

      const actionTd = document.createElement('td');
      actionTd.className = 'row-actions';
      if (writable && !item.reversed) {
        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn-link';
        revBtn.textContent = t('Reverser', 'Reverse');
        revBtn.addEventListener('click', () => ctx.openTransferReversalDialog(item));
        actionTd.append(revBtn);
      }

      const descTd = cell(item.description);
      markNoTranslate(descTd);
      tr.append(
        cell(isoDate(item.occurred_on)),
        voucherTd,
        cell(routeText),
        descTd,
        cell(amountText, 'num'),
        actionTd,
      );
      return tr;
    }),
  );
}

export function renderReconciliationSection(ctx: VerdipapirContext): void {
  const rows = ctx.overview?.gl_reconciliation ?? [];
  const card = el('#reconciliation-card');
  show(card, rows.length > 0);
  if (rows.length === 0) return;

  const tbody = el<HTMLTableSectionElement>('#reconciliation-body');
  const anyDiff = rows.some((r) => r.status === 'avvik');
  el('#reconciliation-summary').textContent = anyDiff
    ? t(
        'Det finnes avvik mellom verdipapirregisteret og hovedboken for valgt år.',
        'There are differences between the securities register and the general ledger for the selected year.',
      )
    : t(
        'Verdipapirregisteret stemmer på øret mot hovedboken per valgt år.',
        'The securities register matches the general ledger to the exact øre for the selected year.',
      );

  tbody.replaceChildren(
    ...rows.map((row) => {
      const tr = document.createElement('tr');
      const accTd = document.createElement('td');
      const link = document.createElement('a');
      link.href = glAccountHref(row.account_number, ctx.year);
      link.className = 'konto-pill';
      link.textContent = row.account_number;
      const desc = document.createElement('span');
      desc.className = 'recon-desc';
      desc.textContent = ` ${row.description}`;
      accTd.append(link, desc);

      const statusTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = row.status === 'avstemt' ? 'pill pill-ok' : 'pill pill-warn';
      badge.textContent =
        row.status === 'avstemt' ? t('Avstemt', 'Reconciled') : t('Avvik', 'Difference');
      statusTd.append(badge);

      tr.append(
        accTd,
        cell(kroner(row.register_book_value), 'num'),
        cell(kroner(row.gl_balance), 'num'),
        cell(kroner(row.difference), 'num'),
        statusTd,
      );
      return tr;
    }),
  );
}

export function bindAccountsForms(ctx: VerdipapirContext): void {
  const trForm = el<HTMLFormElement>('#transfer-form');
  const trStatus = el<HTMLParagraphElement>('#transfer-status');
  const trDate = el<HTMLInputElement>('#tr-date');
  trDate.value = todayIso();

  for (const id of ['#tr-from', '#tr-to', '#tr-amount', '#tr-fee']) {
    el(id).addEventListener('input', updateTransferPreview);
    el(id).addEventListener('change', updateTransferPreview);
  }

  trForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const submitBtn = el<HTMLButtonElement>('#tr-submit');
    if (submitBtn.disabled) return;
    setStatus(trStatus, '');
    const fromAccount = el<HTMLSelectElement>('#tr-from').value;
    const toAccount = el<HTMLSelectElement>('#tr-to').value;
    const occurredOn = trDate.value;
    const amountOre = parseDecimalToOre(el<HTMLInputElement>('#tr-amount').value);
    const feeOre = parseDecimalToOre(el<HTMLInputElement>('#tr-fee').value);

    if (!occurredOn) {
      setStatus(trStatus, t('Velg dato for overføringen.', 'Choose a date for the transfer.'));
      return;
    }
    if (!fromAccount || !toAccount || fromAccount === toAccount) {
      setStatus(
        trStatus,
        t('Fra-konto og til-konto må være to ulike kontoer.', 'From and to accounts must be two different accounts.'),
      );
      return;
    }
    if (amountOre === null || amountOre <= 0n || feeOre === null || feeOre < 0n) {
      setStatus(
        trStatus,
        t('Oppgi et gyldig beløp over 0 kr (og eventuelt gebyr).', 'Enter a valid amount greater than 0 (and optional fee).'),
      );
      return;
    }

    submitBtn.disabled = true;
    void postAccountTransfer(ctx.company.id, {
      occurred_on: occurredOn,
      from_account: fromAccount,
      to_account: toAccount,
      amount: oreToDecimalString(amountOre),
      fee_amount: oreToDecimalString(feeOre),
      description: el<HTMLInputElement>('#tr-desc').value.trim() || null,
    })
      .then(async (posted) => {
        el<HTMLInputElement>('#tr-amount').value = '';
        el<HTMLInputElement>('#tr-fee').value = '0,00';
        el<HTMLInputElement>('#tr-desc').value = '';
        updateTransferPreview();
        await refreshAfterWrite(
          () => ctx.refresh(),
          trStatus,
          t(
            `Overføringen er bokført som bilag ${posted.voucher_no}.`,
            `Transfer posted as voucher ${posted.voucher_no}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          trStatus,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å bokføre overføringen.', 'Could not post the transfer.'),
        );
      })
      .finally(() => {
        submitBtn.disabled = false;
      });
  });

  // Quick 1960 broker / foreign bank account creation
  const brokerForm = el<HTMLFormElement>('#add-broker-form');
  const brokerStatus = el<HTMLParagraphElement>('#add-broker-status');
  brokerForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayManageOrg()) return;
    const saveBtn = el<HTMLButtonElement>('#brk-submit');
    if (saveBtn.disabled) return;
    setStatus(brokerStatus, '');
    const kind = el<HTMLSelectElement>('#brk-kind').value as BankAccountKind;
    const label = el<HTMLInputElement>('#brk-label').value.trim();
    const accountRef = el<HTMLInputElement>('#brk-ref').value.trim();
    const currency = (el<HTMLSelectElement>('#brk-currency').value || 'NOK').trim().toUpperCase();

    if (label === '') {
      setStatus(
        brokerStatus,
        t('Gi kontoen et tydelig navn, f.eks. Nordnet AF-konto.', 'Give the account a clear name, e.g. Nordnet brokerage.'),
      );
      return;
    }
    if (accountRef.length < 2) {
      setStatus(
        brokerStatus,
        t(
          'Oppgi kontonummer, kundenummer eller IBAN (minst 2 tegn).',
          'Enter an account number, client reference, or IBAN (at least 2 characters).',
        ),
      );
      return;
    }

    saveBtn.disabled = true;
    void addBankAccount(ctx.company.id, {
      account: accountRef,
      label,
      account_kind: kind,
      currency,
    })
      .then(async (updatedCompany) => {
        ctx.company = updatedCompany;
        brokerForm.reset();
        el<HTMLSelectElement>('#brk-currency').value = 'NOK';
        const added = updatedCompany.bank_accounts[updatedCompany.bank_accounts.length - 1];
        const gl = added?.ledger_account_number ?? '1960';
        await refreshAfterWrite(
          () => ctx.refresh(false),
          brokerStatus,
          t(
            `Kontoen «${label}» er opprettet med regnskapskonto ${gl}.`,
            `Account "${label}" created with ledger account ${gl}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          brokerStatus,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å opprette kontoen.', 'Could not create the account.'),
        );
      })
      .finally(() => {
        saveBtn.disabled = false;
      });
  });
}
