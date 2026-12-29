import type { BankLine, InternalTransferSuggestion } from '../api';
import { isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import { formatLineDisplay } from './line_display';
import { node, signed, signedFromDecimal, type BankPageContext } from './state';
import {
  compactBankAccountLabel,
  formatOreAsDecimal,
  groupSmartLinesForReview,
  shortTransferAccountName,
  summarizeSelectedSmartLines,
  transferPairKey,
} from './triage_logic';

function accountLabelForLine(ctx: BankPageContext, bankAccountId: number): string | null {
  const accounts = ctx.company?.bank_accounts ?? [];
  if (accounts.length <= 1) return null;
  const acct = accounts.find((item) => item.id === bankAccountId);
  return acct ? compactBankAccountLabel(acct) : null;
}

/** Inline review panel listing every detected internal transfer pair with per-pair checkboxes. */
export function buildTransferReviewDrawer(options: {
  id: string;
  pairs: readonly InternalTransferSuggestion[];
  excludedKeys: Set<string>;
  onToggleKey: (key: string, checked: boolean) => void;
  onToggleAll: (checked: boolean) => void;
  onShowInList: () => void;
}): HTMLElement {
  const { id, pairs, excludedKeys, onToggleKey, onToggleAll, onShowInList } = options;
  const sorted = [...pairs].sort((a, b) => b.booking_date.localeCompare(a.booking_date));
  const selectedPairs = sorted.filter((pair) => !excludedKeys.has(transferPairKey(pair)));
  const allSelected = selectedPairs.length === sorted.length;

  const drawer = node('div', undefined, 'triage-review-drawer');
  drawer.id = id;

  const head = node('div', undefined, 'triage-review-head');
  head.append(
    node(
      'p',
      t(
        'Velg hvilke overføringer som skal avstemmes. Ingenting kobles eller bokføres før du bekrefter.',
        'Choose which transfers to reconcile. Nothing is linked or posted until you confirm.',
      ),
      'muted triage-review-note',
    ),
  );

  const tools = node('div', undefined, 'triage-review-tools');
  if (sorted.length > 1) {
    const toggleAllBtn = node(
      'button',
      allSelected ? t('Fjern alle valg', 'Deselect all') : t('Velg alle', 'Select all'),
      'btn-link triage-review-link',
    );
    toggleAllBtn.type = 'button';
    toggleAllBtn.addEventListener('click', () => onToggleAll(!allSelected));
    tools.append(toggleAllBtn);
  }
  const showListBtn = node(
    'button',
    t('Vis i listen under', 'Show in list below'),
    'btn-link triage-review-link',
  );
  showListBtn.type = 'button';
  showListBtn.addEventListener('click', onShowInList);
  tools.append(showListBtn);
  head.append(tools);
  drawer.append(head);

  const list = node('div', undefined, 'triage-review-list');
  for (const pair of sorted) {
    const key = transferPairKey(pair);
    const checked = !excludedKeys.has(key);
    const fromName = shortTransferAccountName(pair.from_account_label, pair.from_account);
    const toName = shortTransferAccountName(pair.to_account_label, pair.to_account);

    const row = node('label', undefined, 'triage-review-row');
    if (!checked) row.dataset.unchecked = 'true';

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'triage-review-check';
    checkbox.dataset.reviewKey = `transfer:${key}`;
    checkbox.checked = checked;
    checkbox.addEventListener('change', () => onToggleKey(key, checkbox.checked));

    const dateEl = node('span', isoDate(pair.booking_date), 'triage-review-date');
    const body = node('span', undefined, 'triage-review-body');
    body.append(
      node('span', t(`${fromName} til ${toName}`, `${fromName} to ${toName}`), 'triage-review-title'),
    );

    const effectParts: string[] = [];
    if (pair.same_ledger_account) {
      effectParts.push(
        t(
          `Samme hovedbokskonto ${pair.from_ledger_account} · kobler 2 linjer uten nytt bilag`,
          `Same ledger account ${pair.from_ledger_account} · links 2 lines without a new voucher`,
        ),
      );
    } else {
      effectParts.push(
        t(
          `Fører kontooverføringsbilag (${pair.from_ledger_account} til ${pair.to_ledger_account}, mva 0)`,
          `Posts transfer voucher (${pair.from_ledger_account} to ${pair.to_ledger_account}, VAT 0)`,
        ),
      );
    }
    if (pair.paired_booking_date !== pair.booking_date) {
      effectParts.push(
        t(
          `mottatt ${isoDate(pair.paired_booking_date)}`,
          `received ${isoDate(pair.paired_booking_date)}`,
        ),
      );
    }
    body.append(node('span', effectParts.join(' · '), 'muted triage-review-meta'));

    const amountEl = node('span', kroner(pair.amount), 'triage-review-amount');
    row.append(checkbox, dateEl, body, amountEl);
    list.append(row);
  }
  drawer.append(list);

  const voucherCount = selectedPairs.filter((pair) => !pair.same_ledger_account).length;
  const foot = node('div', undefined, 'triage-review-foot muted');
  if (selectedPairs.length === 0) {
    foot.textContent = t('Ingen overføringer valgt.', 'No transfers selected.');
  } else if (voucherCount === 0) {
    foot.textContent = t(
      `${selectedPairs.length} av ${sorted.length} valgt (${selectedPairs.length * 2} linjer) · ingen nye bilag i hovedboken`,
      `${selectedPairs.length} of ${sorted.length} selected (${selectedPairs.length * 2} lines) · no new general ledger vouchers`,
    );
  } else {
    foot.textContent = t(
      `${selectedPairs.length} av ${sorted.length} valgt (${selectedPairs.length * 2} linjer) · ${voucherCount} kontooverføringsbilag føres`,
      `${selectedPairs.length} of ${sorted.length} selected (${selectedPairs.length * 2} lines) · ${voucherCount} transfer ${voucherCount === 1 ? 'voucher' : 'vouchers'} will be posted`,
    );
  }
  drawer.append(foot);

  return drawer;
}

/** Inline review panel listing every bank/card fee & interest line grouped by target voucher. */
export function buildSmartReviewDrawer(options: {
  id: string;
  ctx: BankPageContext;
  lines: readonly BankLine[];
  excludedIds: Set<number>;
  onToggleId: (lineId: number, checked: boolean) => void;
  onToggleAll: (checked: boolean) => void;
  onShowInList: () => void;
}): HTMLElement {
  const { id, ctx, lines, excludedIds, onToggleId, onToggleAll, onShowInList } = options;
  const groups = groupSmartLinesForReview(lines);
  const selection = summarizeSelectedSmartLines(lines, excludedIds);
  const allSelected = selection.selectedLines.length === lines.length;

  const drawer = node('div', undefined, 'triage-review-drawer');
  drawer.id = id;

  const head = node('div', undefined, 'triage-review-head');
  head.append(
    node(
      'p',
      t(
        'Velg hvilke gebyr- og rentelinjer som skal bokføres. Linjer fra samme konto og dato samles i ett bilag uten mva.',
        'Choose which fee and interest lines to post. Lines from the same account and date are grouped into one voucher without VAT.',
      ),
      'muted triage-review-note',
    ),
  );

  const tools = node('div', undefined, 'triage-review-tools');
  if (lines.length > 1) {
    const toggleAllBtn = node(
      'button',
      allSelected ? t('Fjern alle valg', 'Deselect all') : t('Velg alle', 'Select all'),
      'btn-link triage-review-link',
    );
    toggleAllBtn.type = 'button';
    toggleAllBtn.addEventListener('click', () => onToggleAll(!allSelected));
    tools.append(toggleAllBtn);
  }
  const showListBtn = node(
    'button',
    t('Vis i listen under', 'Show in list below'),
    'btn-link triage-review-link',
  );
  showListBtn.type = 'button';
  showListBtn.addEventListener('click', onShowInList);
  tools.append(showListBtn);
  head.append(tools);
  drawer.append(head);

  const list = node('div', undefined, 'triage-review-list');
  const emptyFallback = t('Uten tekst fra banken', 'No description from bank');

  for (const group of groups) {
    const acctLabel = accountLabelForLine(ctx, group.bank_account_id);
    const categoryMeta = `${translateText(group.type_label)} · ${t(`mva ${group.tax_code}`, `VAT ${group.tax_code}`)}`;

    if (group.lines.length > 1) {
      const groupWrap = node('div', undefined, 'triage-review-group');
      const groupSelection = summarizeSelectedSmartLines(group.lines, excludedIds);
      const groupHead = node('div', undefined, 'triage-review-group-head');

      const headLeft = node('div', undefined, 'triage-review-group-info');
      headLeft.append(node('span', isoDate(group.booking_date), 'triage-review-date'));
      if (acctLabel) {
        headLeft.append(node('span', acctLabel, 'bank-acct-pill'));
      }
      headLeft.append(node('span', categoryMeta, 'triage-review-group-cat'));
      headLeft.append(
        node(
          'span',
          groupSelection.selectedLines.length > 1
            ? t(
                `Samles i 1 bilag (${groupSelection.selectedLines.length} linjer)`,
                `Grouped into 1 voucher (${groupSelection.selectedLines.length} lines)`,
              )
            : groupSelection.selectedLines.length === 1
              ? t('1 bilag (1 linje valgt)', '1 voucher (1 line selected)')
              : t('Ingen linjer valgt', 'No lines selected'),
          'triage-review-group-pill',
        ),
      );
      const headAmount = node(
        'span',
        signedFromDecimal(formatOreAsDecimal(groupSelection.totalOre)),
        `triage-review-amount${groupSelection.totalOre < 0 ? ' amount-out' : groupSelection.totalOre > 0 ? ' amount-in' : ''}`,
      );
      groupHead.append(headLeft, headAmount);
      groupWrap.append(groupHead);

      for (const line of group.lines) {
        const checked = !excludedIds.has(line.id);
        const display = formatLineDisplay(line, ctx.company?.name, emptyFallback);
        const row = node('label', undefined, 'triage-review-row triage-review-row-grouped');
        if (!checked) row.dataset.unchecked = 'true';

        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'triage-review-check';
        checkbox.dataset.reviewKey = `smart:${line.id}`;
        checkbox.checked = checked;
        checkbox.addEventListener('change', () => onToggleId(line.id, checkbox.checked));

        const body = node('span', undefined, 'triage-review-body');
        body.append(node('span', display.title, 'triage-review-title'));
        if (display.metaParts.length > 0) {
          body.append(node('span', display.metaParts.join(' · '), 'muted triage-review-meta'));
        }
        const amountEl = node(
          'span',
          signed(line),
          `triage-review-amount${line.direction === 'ut' ? ' amount-out' : ' amount-in'}`,
        );
        row.append(checkbox, body, amountEl);
        groupWrap.append(row);
      }

      list.append(groupWrap);
    } else {
      const line = group.lines[0];
      const checked = !excludedIds.has(line.id);
      const display = formatLineDisplay(line, ctx.company?.name, emptyFallback);
      const row = node('label', undefined, 'triage-review-row');
      if (!checked) row.dataset.unchecked = 'true';

      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.className = 'triage-review-check';
      checkbox.dataset.reviewKey = `smart:${line.id}`;
      checkbox.checked = checked;
      checkbox.addEventListener('change', () => onToggleId(line.id, checkbox.checked));

      const dateEl = node('span', isoDate(line.booking_date), 'triage-review-date');
      const body = node('span', undefined, 'triage-review-body');
      const titleWrap = node('span', undefined, 'triage-review-title-row');
      titleWrap.append(node('span', display.title, 'triage-review-title'));
      if (acctLabel) {
        titleWrap.append(node('span', acctLabel, 'bank-acct-pill'));
      }
      body.append(titleWrap);

      const metaParts = [...display.metaParts, categoryMeta];
      body.append(node('span', metaParts.join(' · '), 'muted triage-review-meta'));

      const amountEl = node(
        'span',
        signed(line),
        `triage-review-amount${line.direction === 'ut' ? ' amount-out' : ' amount-in'}`,
      );
      row.append(checkbox, dateEl, body, amountEl);
      list.append(row);
    }
  }
  drawer.append(list);

  const foot = node('div', undefined, 'triage-review-foot muted');
  if (selection.selectedLines.length === 0) {
    foot.textContent = t('Ingen linjer valgt.', 'No lines selected.');
  } else {
    const signedTotal = signedFromDecimal(formatOreAsDecimal(selection.totalOre));
    foot.textContent = t(
      `${selection.selectedLines.length} av ${lines.length} valgt (${signedTotal}) · føres som ${selection.voucherCount} bilag`,
      `${selection.selectedLines.length} of ${lines.length} selected (${signedTotal}) · posted as ${selection.voucherCount} ${selection.voucherCount === 1 ? 'voucher' : 'vouchers'}`,
    );
  }
  drawer.append(foot);

  return drawer;
}
