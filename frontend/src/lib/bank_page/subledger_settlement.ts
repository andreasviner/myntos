import type { CashFlowType, Direction, Party, SubledgerReport } from '../api';
import { fromOre, toOre } from '../bank-rules';
import { kroner } from '../format';
import { t, translateText } from '../i18n';

export interface SubledgerSettlementTarget {
  accountNumber: '1500' | '2400';
  partyType: 'kunde' | 'leverandor';
}

const SUBLEDGER_TARGETS: Readonly<Record<string, SubledgerSettlementTarget>> = {
  kundefordring_oppgjor: { accountNumber: '1500', partyType: 'kunde' },
  leverandorgjeld_oppgjor: { accountNumber: '2400', partyType: 'leverandor' },
};

/** Resolve control account and required party role for 1500/2400 settlement categories. */
export function subledgerTargetForType(
  typeCode: string | null | undefined,
): SubledgerSettlementTarget | null {
  if (!typeCode) return null;
  return SUBLEDGER_TARGETS[typeCode] ?? null;
}

/** Whether `typeCode` settles a customer/supplier subledger control account (1500 or 2400). */
export function isSubledgerSettlementType(typeCode: string | null | undefined): boolean {
  return subledgerTargetForType(typeCode) !== null;
}

/**
 * Cutoff date for open subledger balances on `/bank/`.
 *
 * Includes next calendar year so opening balances prepared in December for the
 * upcoming financial year (e.g. 2027-01-01) appear immediately when booking.
 */
export function subledgerCutoffDateIso(now: Date = new Date()): string {
  return `${now.getFullYear() + 1}-12-31`;
}

/** Map `party_id -> closing_balance` from a subledger report. */
export function buildOpenBalanceMap(report: SubledgerReport | null): Map<number, string> {
  const balances = new Map<number, string>();
  if (report === null) return balances;
  for (const row of report.parties) {
    balances.set(row.party_id, row.closing_balance);
  }
  return balances;
}

export interface PartitionedSubledgerParties {
  open: { party: Party; balance: string; balanceOre: number }[];
  other: Party[];
}

/**
 * Filter company parties to `partyType` and split into open-balance parties first
 * (largest receivable/payable first) and remaining parties alphabetically.
 */
export function partitionPartiesForSubledger(
  parties: readonly Party[],
  partyType: 'kunde' | 'leverandor',
  openBalances: ReadonlyMap<number, string>,
): PartitionedSubledgerParties {
  const matching = parties.filter((party) => party.party_type === partyType);
  const open: { party: Party; balance: string; balanceOre: number }[] = [];
  const other: Party[] = [];

  for (const party of matching) {
    const raw = openBalances.get(party.id);
    const ore = raw !== undefined ? (toOre(raw) ?? 0) : 0;
    if (raw !== undefined && ore > 0) {
      open.push({ party, balance: raw, balanceOre: ore });
    } else {
      other.push(party);
    }
  }

  open.sort((a, b) => b.balanceOre - a.balanceOre || a.party.name.localeCompare(b.party.name, 'nb'));
  other.sort((a, b) => a.name.localeCompare(b.name, 'nb'));
  return { open, other };
}

export interface SubledgerImpactSummary {
  tone: 'settled' | 'partial' | 'over' | 'none';
  text: string;
}

/**
 * Compute exact-øre subledger balance impact for a selected customer or supplier.
 */
export function describeSubledgerImpact(
  partyType: 'kunde' | 'leverandor',
  openBalance: string | undefined,
  lineAmount: string,
): SubledgerImpactSummary {
  const openOre = openBalance !== undefined ? (toOre(openBalance) ?? 0) : 0;
  const lineOre = toOre(lineAmount) ?? 0;

  if (openBalance === undefined || openOre <= 0) {
    return {
      tone: 'none',
      text:
        partyType === 'kunde'
          ? t(
              'Ingen åpen saldo på konto 1500 for denne kunden nå.',
              'No open balance on account 1500 for this customer right now.',
            )
          : t(
              'Ingen åpen saldo på konto 2400 for denne leverandøren nå.',
              'No open balance on account 2400 for this supplier right now.',
            ),
    };
  }

  const diffOre = openOre - lineOre;
  if (diffOre === 0) {
    return {
      tone: 'settled',
      text:
        partyType === 'kunde'
          ? t(
              `Åpen saldo på konto 1500: ${kroner(openBalance)}. Nulles til 0,00 kr etter denne innbetalingen.`,
              `Open balance on account 1500: ${kroner(openBalance)}. Cleared to NOK 0.00 after this payment.`,
            )
          : t(
              `Åpen saldo på konto 2400: ${kroner(openBalance)}. Nulles til 0,00 kr etter denne betalingen.`,
              `Open balance on account 2400: ${kroner(openBalance)}. Cleared to NOK 0.00 after this payment.`,
            ),
    };
  }

  if (diffOre > 0) {
    const remaining = fromOre(diffOre);
    return {
      tone: 'partial',
      text:
        partyType === 'kunde'
          ? t(
              `Åpen saldo på konto 1500: ${kroner(openBalance)}. Gjenstår ${kroner(remaining)} etter denne innbetalingen.`,
              `Open balance on account 1500: ${kroner(openBalance)}. ${kroner(remaining)} remaining after this payment.`,
            )
          : t(
              `Åpen saldo på konto 2400: ${kroner(openBalance)}. Gjenstår ${kroner(remaining)} etter denne betalingen.`,
              `Open balance on account 2400: ${kroner(openBalance)}. ${kroner(remaining)} remaining after this payment.`,
            ),
    };
  }

  const excess = fromOre(-diffOre);
  return {
    tone: 'over',
    text:
      partyType === 'kunde'
        ? t(
            `Åpen saldo på konto 1500: ${kroner(openBalance)}. Innbetalingen er ${kroner(excess)} høyere enn saldoen (kunden får tilgodehavende).`,
            `Open balance on account 1500: ${kroner(openBalance)}. The payment exceeds the balance by ${kroner(excess)} (customer credit balance).`,
          )
        : t(
            `Åpen saldo på konto 2400: ${kroner(openBalance)}. Betalingen er ${kroner(excess)} høyere enn saldoen.`,
            `Open balance on account 2400: ${kroner(openBalance)}. The payment exceeds the balance by ${kroner(excess)}.`,
          ),
  };
}

/** Confirmation prompt if the user submits a 1500/2400 settlement without picking a party while open balances exist. */
export function missingSubledgerPartyConfirmMessage(partyType: 'kunde' | 'leverandor'): string {
  return partyType === 'kunde'
    ? t(
        'Du har ikke valgt kunde. Uten kunde vil ikke innbetalingen nulles mot kundens saldo i kundereskontroen (konto 1500).\n\nVil du føre bilaget uten kunde likevel?',
        'You have not selected a customer. Without a customer, this payment will not clear the customer balance in the customer subledger (account 1500).\n\nPost the voucher without a customer anyway?',
      )
    : t(
        'Du har ikke valgt leverandør. Uten leverandør vil ikke betalingen nulles mot leverandørens saldo i leverandørreskontroen (konto 2400).\n\nVil du føre bilaget uten leverandør likevel?',
        'You have not selected a supplier. Without a supplier, this payment will not clear the supplier balance in the supplier subledger (account 2400).\n\nPost the voucher without a supplier anyway?',
      );
}

/** Whether `openBalances` has at least one party with a positive open balance. */
export function hasPositiveOpenBalance(openBalances: ReadonlyMap<number, string>): boolean {
  for (const raw of openBalances.values()) {
    if ((toOre(raw) ?? 0) > 0) return true;
  }
  return false;
}

/**
 * Fill a bank-line category `<select>` with primary categories first and
 * reversals grouped in an `<optgroup>`, matching `/kontantstrom/`.
 */
export function populateLineTypeSelect(
  select: HTMLSelectElement,
  types: readonly CashFlowType[],
  direction: Direction,
): void {
  const prev = select.value;
  select.replaceChildren();
  const dirTypes = types.filter((entry) => entry.direction === direction);
  const primary = dirTypes.filter((entry) => entry.reverses === null);
  const reversals = dirTypes.filter((entry) => entry.reverses !== null);

  for (const entry of primary) {
    const option = document.createElement('option');
    option.value = entry.code;
    option.textContent = translateText(entry.label);
    select.append(option);
  }
  if (reversals.length > 0) {
    const group = document.createElement('optgroup');
    group.label =
      direction === 'inn'
        ? t('Penger tilbake på et kjøp', 'Refund on a purchase')
        : t('Kreditnota til en kunde', 'Credit note to a customer');
    for (const entry of reversals) {
      const option = document.createElement('option');
      option.value = entry.code;
      option.textContent = translateText(entry.label);
      group.append(option);
    }
    select.append(group);
  }
  if (prev && Array.from(select.options).some((opt) => opt.value === prev)) {
    select.value = prev;
  }
}

/**
 * Populate a customer-only or supplier-only party `<select>` with open
 * subledger balances highlighted first.
 */
export function populateSubledgerPartySelect(
  select: HTMLSelectElement,
  parties: readonly Party[],
  partyType: 'kunde' | 'leverandor',
  openBalances: ReadonlyMap<number, string>,
): PartitionedSubledgerParties {
  const prev = select.value;
  const partitioned = partitionPartiesForSubledger(parties, partyType, openBalances);
  select.replaceChildren();

  const totalCount = partitioned.open.length + partitioned.other.length;
  const none = document.createElement('option');
  none.value = '';
  none.textContent =
    totalCount === 0
      ? partyType === 'kunde'
        ? t('Ingen kunder registrert ennå', 'No customers registered yet')
        : t('Ingen leverandører registrert ennå', 'No suppliers registered yet')
      : partyType === 'kunde'
        ? t('Velg kunde …', 'Choose customer …')
        : t('Velg leverandør …', 'Choose supplier …');
  select.append(none);

  if (partitioned.open.length > 0) {
    const openGroup = document.createElement('optgroup');
    openGroup.label =
      partyType === 'kunde'
        ? t('Kunder med åpen saldo (konto 1500)', 'Customers with open balance (account 1500)')
        : t('Leverandører med åpen saldo (konto 2400)', 'Suppliers with open balance (account 2400)');
    for (const { party, balance } of partitioned.open) {
      const opt = document.createElement('option');
      opt.value = String(party.id);
      opt.textContent = t(
        `${party.name} · åpen saldo ${kroner(balance)}`,
        `${party.name} · open balance ${kroner(balance)}`,
      );
      openGroup.append(opt);
    }
    select.append(openGroup);
  }

  if (partitioned.other.length > 0) {
    const otherGroup = document.createElement('optgroup');
    otherGroup.label =
      partitioned.open.length > 0
        ? partyType === 'kunde'
          ? t('Øvrige kunder', 'Other customers')
          : t('Øvrige leverandører', 'Other suppliers')
        : partyType === 'kunde'
          ? t('Kunder', 'Customers')
          : t('Leverandører', 'Suppliers');
    for (const party of partitioned.other) {
      const opt = document.createElement('option');
      opt.value = String(party.id);
      opt.textContent = party.name;
      otherGroup.append(opt);
    }
    select.append(otherGroup);
  }

  if (prev && Array.from(select.options).some((opt) => opt.value === prev)) {
    select.value = prev;
  } else {
    select.value = '';
  }

  return partitioned;
}

export interface SubledgerPartyFieldElements {
  partyField: HTMLLabelElement;
  partyLabel: HTMLSpanElement;
  partySelect: HTMLSelectElement;
  partyBalanceHint: HTMLSpanElement;
  partyEmptyHint: HTMLSpanElement;
}

/** Update the inline bank-line party field when switching category or party selection. */
export function syncSubledgerPartyField(
  els: SubledgerPartyFieldElements,
  options: {
    typeCode: string;
    lineAmount: string;
    parties: readonly Party[];
    customerOpenBalances: ReadonlyMap<number, string>;
    supplierOpenBalances: ReadonlyMap<number, string>;
    populateAllParties: () => void;
    repopulateOptions: boolean;
  },
): void {
  const target = subledgerTargetForType(options.typeCode);
  if (target === null) {
    els.partyLabel.textContent = t('Motpart (valgfritt)', 'Party (optional)');
    if (options.repopulateOptions) {
      const prev = els.partySelect.value;
      options.populateAllParties();
      if (prev && Array.from(els.partySelect.options).some((opt) => opt.value === prev)) {
        els.partySelect.value = prev;
      }
    }
    els.partyField.hidden = options.parties.length === 0;
    els.partyBalanceHint.hidden = true;
    els.partyBalanceHint.textContent = '';
    delete els.partyBalanceHint.dataset.tone;
    els.partyEmptyHint.hidden = true;
    return;
  }

  const balances =
    target.partyType === 'kunde' ? options.customerOpenBalances : options.supplierOpenBalances;
  els.partyLabel.textContent =
    target.partyType === 'kunde'
      ? t('Kunde (konto 1500)', 'Customer (account 1500)')
      : t('Leverandør (konto 2400)', 'Supplier (account 2400)');
  els.partyField.hidden = false;

  let hasAnyOfRole = options.parties.some((party) => party.party_type === target.partyType);
  if (options.repopulateOptions) {
    const partitioned = populateSubledgerPartySelect(
      els.partySelect,
      options.parties,
      target.partyType,
      balances,
    );
    hasAnyOfRole = partitioned.open.length + partitioned.other.length > 0;
  }

  if (!hasAnyOfRole) {
    els.partyEmptyHint.replaceChildren();
    const link = document.createElement('a');
    link.href = '/parter/';
    link.textContent = t('Kunder og leverandører', 'Customers and suppliers');
    if (target.partyType === 'kunde') {
      els.partyEmptyHint.append(
        document.createTextNode(t('Opprett kunden under ', 'Add the customer under ')),
        link,
        document.createTextNode(
          t(
            ' for å nulle ut kundereskontroen (1500), eller før uten kunde hvis saldoen ikke er fordelt per kunde.',
            ' to clear the customer subledger (1500), or post without a customer if the balance is unallocated.',
          ),
        ),
      );
    } else {
      els.partyEmptyHint.append(
        document.createTextNode(t('Opprett leverandøren under ', 'Add the supplier under ')),
        link,
        document.createTextNode(
          t(
            ' for å nulle ut leverandørreskontroen (2400), eller før uten leverandør hvis saldoen ikke er fordelt per leverandør.',
            ' to clear the supplier subledger (2400), or post without a supplier if the balance is unallocated.',
          ),
        ),
      );
    }
    els.partyEmptyHint.hidden = false;
    els.partyBalanceHint.hidden = true;
    els.partyBalanceHint.textContent = '';
    delete els.partyBalanceHint.dataset.tone;
    return;
  }

  els.partyEmptyHint.hidden = true;
  const pickedId = els.partySelect.value ? Number(els.partySelect.value) : null;
  if (pickedId === null || Number.isNaN(pickedId)) {
    els.partyBalanceHint.hidden = true;
    els.partyBalanceHint.textContent = '';
    delete els.partyBalanceHint.dataset.tone;
    return;
  }

  const impact = describeSubledgerImpact(target.partyType, balances.get(pickedId), options.lineAmount);
  els.partyBalanceHint.textContent = impact.text;
  els.partyBalanceHint.dataset.tone = impact.tone;
  els.partyBalanceHint.hidden = false;
}

