/**
 * Pure presentation helpers for the reconciliation center, guided tax bookings,
 * and Brønnøysundregistrene counterparty compliance warnings.
 *
 * All money arithmetic happens on the backend with exact `Decimal` values;
 * helpers here only format labels, derive UI badge tones, validate date inputs,
 * and build read-only previews of the two-line forskuddsskatt voucher.
 */

import type {
  BankPsd2Summary,
  CounterpartyRegisterStatus,
  PlannedTaxLine,
  ReconciliationCheck,
  ReconciliationCheckStatus,
  ReconciliationSummary,
  RegisterCheckItem,
  SettlementDirection,
} from './api';
import { isZeroDecimal, normaliseAmount } from './amount';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import { safeNext } from './session';

export type BadgeTone = 'ok' | 'warn' | 'error' | 'muted';

export interface StatusPresentation {
  label: string;
  tone: BadgeTone;
}

export function reconciliationStatusBadge(status: ReconciliationCheckStatus): StatusPresentation {
  switch (status) {
    case 'avstemt':
      return { label: 'Avstemt', tone: 'ok' };
    case 'avvik':
      return { label: 'Avvik', tone: 'error' };
    case 'mangler_grunnlag':
      return { label: 'Mangler grunnlag', tone: 'warn' };
    case 'ikke_relevant':
      return { label: 'Ikke relevant', tone: 'muted' };
  }
}

export function registerStatusBadge(result: RegisterCheckItem): StatusPresentation {
  if (result.warnings.length > 0) {
    const hasCritical = result.warnings.some((item) => item.severity === 'kritisk');
    if (result.warnings.some((item) => item.code === 'konkurs')) {
      return { label: 'Konkurs', tone: 'error' };
    }
    if (result.warnings.some((item) => item.code === 'slettet')) {
      return { label: 'Slettet', tone: 'error' };
    }
    if (result.warnings.some((item) => item.code === 'under_tvangsavvikling')) {
      return { label: 'Tvangsavvikling', tone: 'warn' };
    }
    if (result.warnings.some((item) => item.code === 'under_avvikling')) {
      return { label: 'Under avvikling', tone: 'warn' };
    }
    if (result.warnings.some((item) => item.code === 'ikke_mva_registrert')) {
      return { label: 'Ikke mva-reg.', tone: 'warn' };
    }
    return {
      label: hasCritical ? 'Kritisk varsel' : 'Varsel',
      tone: hasCritical ? 'error' : 'warn',
    };
  }

  return statusOnlyBadge(result.register_status);
}

function statusOnlyBadge(status: CounterpartyRegisterStatus): StatusPresentation {
  switch (status) {
    case 'ok':
      return { label: 'OK i Brreg', tone: 'ok' };
    case 'advarsel':
      return { label: 'Varsel', tone: 'warn' };
    case 'slettet':
      return { label: 'Slettet', tone: 'error' };
    case 'ikke_funnet':
      return { label: 'Ikke funnet', tone: 'warn' };
    case 'mangler_orgnr':
      return { label: 'Uten orgnr', tone: 'muted' };
    case 'utilgjengelig':
      return { label: 'Brreg utilgjengelig', tone: 'muted' };
  }
}

export function settlementDirectionLabel(direction: SettlementDirection): string {
  switch (direction) {
    case 'restskatt':
      return 'Restskatt å betale';
    case 'tilgode':
      return 'Skatt til gode';
    case 'oppgjort':
      return 'Går i null (oppgjort)';
  }
}

/**
 * Summarise the 6 reconciliation checks into a single Bokmål status line.
 */
export function describeReconciliationSummary(summary: ReconciliationSummary): string {
  if (summary.avvik_antall > 0) {
    return summary.avvik_antall === 1
      ? t(
          '1 område har avvik som bør følges opp før periodelås eller årsavslutning.',
          '1 area has discrepancies to review before period lock or year-end closing.',
        )
      : t(
          `${summary.avvik_antall} områder har avvik som bør følges opp før periodelås eller årsavslutning.`,
          `${summary.avvik_antall} areas have discrepancies to review before period lock or year-end closing.`,
        );
  }
  if (summary.mangler_grunnlag_antall > 0) {
    return summary.mangler_grunnlag_antall === 1
      ? t(
          'Ingen avvik funnet, men 1 område mangler eksternt grunnlag.',
          'No discrepancies found, but 1 area is missing external documentation.',
        )
      : t(
          `Ingen avvik funnet, men ${summary.mangler_grunnlag_antall} områder mangler eksternt grunnlag.`,
          `No discrepancies found, but ${summary.mangler_grunnlag_antall} areas are missing external documentation.`,
        );
  }
  return t(
    'Alle relevante områder er avstemt per valgt dato.',
    'All relevant areas are reconciled as of the selected date.',
  );
}

/**
 * Compute the default cutoff date for a given reconciliation year:
 * today for the current year, 31 December for any past or future year.
 */
export function defaultAsOfForYear(year: number, todayIsoDate: string): string {
  const currentYear = Number(todayIsoDate.slice(0, 4));
  if (year === currentYear) return todayIsoDate;
  return `${year}-12-31`;
}

/**
 * Parse an optional decimal input string; returns null when empty, `undefined`
 * when invalid, and the normalised decimal string otherwise.
 */
export function parseOptionalAmount(raw: string): string | null | undefined {
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const parsed = normaliseAmount(trimmed, 2);
  return parsed === null ? undefined : parsed;
}

/**
 * Format an optional monetary string from the reconciliation report.
 */
export function formatOptionalKroner(amount: string | null): string {
  if (amount === null) return '-';
  return kroner(amount);
}

/** Render one reconciliation check card safely via DOM textContent. */
export function renderReconciliationCheckCard(
  check: ReconciliationCheck,
  bankPsd2?: BankPsd2Summary,
): HTMLElement {
  const card = document.createElement('article');
  card.className = 'card check-card';

  const badgeInfo = reconciliationStatusBadge(check.status);
  const head = document.createElement('div');
  head.className = 'check-head';

  const titleWrap = document.createElement('div');
  const title = document.createElement('h3');
  title.className = 'check-title';
  title.textContent = check.title;
  const accounts = document.createElement('p');
  accounts.className = 'check-accounts';
  accounts.textContent =
    check.accounts.length > 0
      ? t(`Kontoer: ${check.accounts.join(', ')}`, `Accounts: ${check.accounts.join(', ')}`)
      : t('Ingen kontoer', 'No accounts');
  titleWrap.append(title, accounts);

  const pill = document.createElement('span');
  pill.className = `status-pill tone-${badgeInfo.tone}`;
  pill.textContent = badgeInfo.label;

  head.append(titleWrap, pill);
  card.append(head);

  const summary = document.createElement('p');
  summary.className = 'check-summary';
  summary.textContent = check.summary;
  card.append(summary);

  if (
    check.gl_balance !== null ||
    check.reference_balance !== null ||
    check.difference !== null
  ) {
    const triplet = document.createElement('div');
    triplet.className = 'balance-triplet';

    const cells: Array<{ label: string; value: string; highlightError?: boolean }> = [
      { label: 'Hovedbok', value: formatOptionalKroner(check.gl_balance) },
      { label: 'Grunnlag', value: formatOptionalKroner(check.reference_balance) },
      {
        label: 'Avvik',
        value: formatOptionalKroner(check.difference),
        highlightError:
          check.difference !== null && !isZeroDecimal(check.difference, { emptyIsZero: true }),
      },
    ];

    for (const item of cells) {
      const box = document.createElement('div');
      box.className = 'balance-cell';
      const lbl = document.createElement('span');
      lbl.className = 'balance-label';
      lbl.textContent = item.label;
      const val = document.createElement('span');
      val.className =
        item.highlightError === true
          ? 'balance-amount balance-diff-error'
          : 'balance-amount';
      val.textContent = item.value;
      box.append(lbl, val);
      triplet.append(box);
    }
    card.append(triplet);
  }

  if (check.metrics.length > 0) {
    const dl = document.createElement('dl');
    dl.className = 'metric-list';
    for (const metric of check.metrics) {
      const row = document.createElement('div');
      row.className = 'metric-row';
      const dt = document.createElement('dt');
      dt.textContent = metric.label;
      const dd = document.createElement('dd');
      dd.textContent = metric.amount !== null ? kroner(metric.amount) : metric.value;
      row.append(dt, dd);
      dl.append(row);
    }
    card.append(dl);
  }

  if (check.issues.length > 0) {
    const ul = document.createElement('ul');
    ul.className = 'issue-list';
    for (const issue of check.issues) {
      const li = document.createElement('li');
      li.textContent = issue;
      ul.append(li);
    }
    card.append(ul);
  }

  if (
    check.code === 'bank' &&
    bankPsd2 !== undefined &&
    (bankPsd2.psd2_connected_count > 0 || bankPsd2.psd2_expiring_consents > 0)
  ) {
    const note = document.createElement('div');
    note.className = 'psd2-status-note';
    if (bankPsd2.psd2_expiring_consents > 0) {
      note.dataset.tone = 'warn';
    }

    if (bankPsd2.psd2_connected_count > 0) {
      const row = document.createElement('div');
      row.className = 'psd2-status-row';
      const text = document.createElement('p');
      text.className = 'psd2-status-text';
      const acctLabel =
        bankPsd2.psd2_connected_count === 1
          ? t('1 tilkoblet konto', '1 connected account')
          : t(
              `${bankPsd2.psd2_connected_count} tilkoblede kontoer`,
              `${bankPsd2.psd2_connected_count} connected accounts`,
            );
      const syncPart =
        bankPsd2.psd2_last_synced_at !== null
          ? t(
              ` · Sist synkronisert ${isoDate(bankPsd2.psd2_last_synced_at)}`,
              ` · Last synced ${isoDate(bankPsd2.psd2_last_synced_at)}`,
            )
          : t(' · Ikke synkronisert ennå', ' · Not synced yet');
      text.textContent = t(
        `Bankkobling (PSD2): ${acctLabel}${syncPart}`,
        `Bank connection (PSD2): ${acctLabel}${syncPart}`,
      );

      const bankLink = document.createElement('a');
      bankLink.className = 'psd2-status-link';
      bankLink.href = '/organisasjon/#bankintegrasjon';
      bankLink.textContent = t('Bankintegrasjon →', 'Bank integration →');
      row.append(text, bankLink);
      note.append(row);
    }

    if (bankPsd2.psd2_expiring_consents > 0) {
      const renewLink = document.createElement('a');
      renewLink.className = 'psd2-expiry-link';
      renewLink.href = '/organisasjon/#bankintegrasjon';
      renewLink.textContent = t(
        'Banksamtykke utløper snart eller har utløpt. Forny med BankID →',
        'Bank consent expires soon or has expired. Renew with BankID →',
      );
      note.append(renewLink);
    }

    card.append(note);
  }

  const footer = document.createElement('div');
  footer.className = 'check-footer';
  const link = document.createElement('a');
  link.className = 'btn btn-ghost btn-small';
  link.href = safeNext(check.drilldown_href);
  link.textContent = `${check.drilldown_label} ->`;
  footer.append(link);
  card.append(footer);

  return card;
}

/** Render planned tax voucher lines and optional sum footer without float parsing. */
export function renderTaxLinesTable(
  tbody: HTMLTableSectionElement,
  lines: PlannedTaxLine[],
  tfoot?: HTMLTableSectionElement,
  totals?: { debit: string; credit: string },
): void {
  tbody.replaceChildren(
    ...lines.map((line) => {
      const tr = document.createElement('tr');
      const tdAccount = document.createElement('td');
      tdAccount.textContent = `${line.account_number} ${line.account_description}`;
      const tdDesc = document.createElement('td');
      tdDesc.textContent = line.description;
      const tdDebit = document.createElement('td');
      tdDebit.className = 'num';
      tdDebit.textContent = isZeroDecimal(line.debit, { emptyIsZero: true })
        ? '-'
        : kroner(line.debit);
      const tdCredit = document.createElement('td');
      tdCredit.className = 'num';
      tdCredit.textContent = isZeroDecimal(line.credit, { emptyIsZero: true })
        ? '-'
        : kroner(line.credit);
      tr.append(tdAccount, tdDesc, tdDebit, tdCredit);
      return tr;
    }),
  );

  if (tfoot !== undefined && totals !== undefined) {
    const tr = document.createElement('tr');
    const tdLabel = document.createElement('th');
    tdLabel.colSpan = 2;
    tdLabel.textContent = 'Sum';
    const tdDebit = document.createElement('th');
    tdDebit.className = 'num';
    tdDebit.textContent = kroner(totals.debit);
    const tdCredit = document.createElement('th');
    tdCredit.className = 'num';
    tdCredit.textContent = kroner(totals.credit);
    tr.append(tdLabel, tdDebit, tdCredit);
    tfoot.replaceChildren(tr);
  }
}

/**
 * Build a read-only preview of the 2-line forskuddsskatt voucher so users can
 * inspect the debit/credit accounts before posting (including the ENK rule).
 */
export function buildForskuddsskattPreviewLines(params: {
  organisationForm: string | null;
  incomeYear: number;
  term: number | null;
  amount: string;
}): { isEnk: boolean; explanation: string; lines: PlannedTaxLine[] } {
  const isEnk = (params.organisationForm ?? '').trim().toUpperCase() === 'ENK';
  const termText = params.term !== null ? `, termin ${params.term}` : '';
  const description = `Forskuddsskatt ${params.incomeYear}${termText}`;

  if (isEnk) {
    return {
      isEnk: true,
      explanation:
        'For enkeltpersonforetak (ENK) er personlig forskuddsskatt en privat kostnad og aldri en fradragsberettiget driftskostnad. Betaling fra bedriftskonto føres derfor som privatuttak (Debet 2060 / Kredit 1920).',
      lines: [
        {
          account_number: '2060',
          account_description: 'Privatkonto',
          description,
          debit: params.amount,
          credit: '0.00',
        },
        {
          account_number: '1920',
          account_description: 'Bankinnskudd',
          description,
          debit: '0.00',
          credit: params.amount,
        },
      ],
    };
  }

  return {
    isEnk: false,
    explanation:
      'For aksjeselskap føres betalt forskuddsskatt mot balansekonto 2540 Forskuddsskatt (Debet 2540 / Kredit 1920) frem til skatteoppgjøret gjøres opp.',
    lines: [
      {
        account_number: '2540',
        account_description: 'Forskuddsskatt',
        description,
        debit: params.amount,
        credit: '0.00',
      },
      {
        account_number: '1920',
        account_description: 'Bankinnskudd',
        description,
        debit: '0.00',
        credit: params.amount,
      },
    ],
  };
}
