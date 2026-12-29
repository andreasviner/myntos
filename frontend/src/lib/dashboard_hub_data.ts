/**
 * Pure data builders for the two-column dashboard workbench (`#overview-hub`):
 * left «Trenger handling» action queue and right adaptive bank/cash card
 * («Bank i sanntid» when PSD2 is connected, «Bank og kasse» from booked GL
 * accounts when not).
 *
 * All money math uses exact BigInt øre (`parseOre` / `formatOre`), never float.
 */

import type { CashForecast, Company, Frist, Frister, Summary } from './api';
import type { OpenBankingOverviewResponse } from './api_bank_payments';
import { formatPsd2AccountAmount } from './dashboard_psd2';
import { isoDate, isoToUtcDayMs as utcDayMs, kontonummer, kroner } from './format';
import { placeFor } from './frister';
import { t } from './i18n';
import { formatOre, formatSignedKroner, parseOre } from './likviditet';
import { booksBehind } from './regnskap';
import { canInCompany, isTestCompany } from './session';

export type HubActionTone = 'over' | 'warn' | 'neutral';

export interface HubActionItem {
  id: string;
  label: string;
  meta: string | null;
  value: string | null;
  href: string;
  tone: HubActionTone;
}

export interface HubActionQueueModel {
  items: HubActionItem[];
  totalCount: number;
  badgeText: string;
  badgeTone: 'ok' | 'warn' | 'over' | 'neutral';
  emptyTitle: string;
  emptyHint: string;
  footerLinks: HubLink[];
}

export interface HubBankAccountRow {
  name: string;
  meta: string;
  primaryBalance: string;
  secondaryBalance: string | null;
}

export interface HubBankMetric {
  label: string;
  value: string;
  note: string | null;
  tone: 'ok' | 'warn' | 'danger' | 'neutral';
  href?: string;
}

export interface HubLink {
  label: string;
  href: string;
}

export interface HubBankModel {
  mode: 'live' | 'booked';
  title: string;
  subtitle: string;
  showSyncButton: boolean;
  headerLink: HubLink;
  accounts: HubBankAccountRow[];
  metrics: HubBankMetric[];
  footerLinks: HubLink[];
}

export interface HubDataInput {
  company: Company;
  summary: Summary | null;
  forecast: CashForecast | null;
  frister: Frister | null;
  psd2: OpenBankingOverviewResponse | null;
}

const MAX_VISIBLE_ACTIONS = 6;
const IMMINENT_DEADLINE_DAYS = 14;
const MAX_BOOKED_ACCOUNTS = 4;

function daysBetween(targetIso: string, todayIso: string): number {
  return Math.round((utcDayMs(targetIso) - utcDayMs(todayIso)) / 86_400_000);
}

function formatDeadlineDistance(days: number): string {
  if (days === 0) return t('i dag', 'today');
  if (days === 1) return t('i morgen', 'tomorrow');
  return t(`om ${days} dager`, `in ${days} days`);
}

function isPrivateCompany(company: Company): boolean {
  return company.is_private === true || company.orgnr === null;
}

function countOverdueByCategory(
  forecast: CashForecast | null,
  category: 'kundefordring' | 'leverandorgjeld',
): number {
  if (forecast === null) return 0;
  return forecast.overdue_items.filter((item) => {
    if (item.category !== category) return false;
    const ore = parseOre(item.amount);
    // Exclude positive supplier credit notes from the overdue-to-pay supplier count.
    return category === 'leverandorgjeld' ? ore < 0n : ore > 0n;
  }).length;
}

/**
 * Decide whether the two-column dashboard hub should be visible.
 *
 * Hidden during the Day-1 First-Action Hub unless the company already has live
 * bank accounts/alerts or unhandled inbox documents waiting.
 */
export function shouldShowDashboardHub(params: {
  firstRunVisible: boolean;
  company: Company;
  psd2: OpenBankingOverviewResponse | null;
}): boolean {
  if (!params.firstRunVisible) return true;
  if (typeof params.company.unbooked_incoming_count === 'number' && params.company.unbooked_incoming_count > 0) {
    return true;
  }
  const psd2 = params.psd2;
  if (psd2 === null) return false;
  return (
    psd2.connected_accounts.length > 0 ||
    psd2.partly_signed_count > 0 ||
    psd2.pending_approvals_count > 0 ||
    psd2.completed_unbooked_count > 0 ||
    psd2.expiring_consents.length > 0 ||
    psd2.unmatched_bank_lines_count > 0
  );
}

/**
 * Build the priority-ordered «Trenger handling» action queue from data already
 * loaded on `/`. Works identically for companies with and without live PSD2.
 */
export function buildHubActionQueue(input: HubDataInput): HubActionQueueModel {
  const { company, summary, forecast, frister, psd2 } = input;
  const items: HubActionItem[] = [];
  const isPrivate = isPrivateCompany(company);
  const behind = summary !== null ? booksBehind(summary) : null;

  // 1. Overdue statutory deadlines (directly cost money / late fees).
  if (frister !== null) {
    const overdueDeadlines = frister.frister.filter((f) => f.is_overdue);
    const directOverdue = overdueDeadlines.slice(0, overdueDeadlines.length > 2 ? 1 : 2);
    for (const frist of directOverdue) {
      const place = placeFor(frist);
      items.push({
        id: `overdue-frist-${frist.kind}-${frist.deadline}`,
        label: frist.label,
        meta: t(`Frist ${isoDate(frist.deadline)}`, `Due ${isoDate(frist.deadline)}`),
        value: t('Over fristen', 'Overdue'),
        href: place?.href ?? '/frister/',
        tone: 'over',
      });
    }
    if (overdueDeadlines.length > 2) {
      const remaining = overdueDeadlines.length - 1;
      items.push({
        id: 'overdue-frister-more',
        label: t(
          `${remaining} flere frister over fristen`,
          `${remaining} more overdue deadlines`,
        ),
        meta: t('Se hele fristlisten', 'View all deadlines'),
        value: t('Over fristen', 'Overdue'),
        href: '/frister/',
        tone: 'over',
      });
    }
  }

  // 2. Urgent PSD2 approvals & expiring bank consents.
  if (psd2 !== null) {
    if (psd2.partly_signed_count > 0) {
      const n = psd2.partly_signed_count;
      items.push({
        id: 'psd2-partly-signed',
        label: t(
          `${n} ${n === 1 ? 'betaling' : 'betalinger'} venter på 2. BankID-signatur`,
          `${n} ${n === 1 ? 'payment awaits' : 'payments await'} 2nd BankID signature`,
        ),
        meta: t('To-personers godkjenning i banken', 'Two-person approval in bank'),
        value: String(n),
        href: '/organisasjon/#bankintegrasjon',
        tone: 'warn',
      });
    }
    if (psd2.pending_approvals_count > 0) {
      const n = psd2.pending_approvals_count;
      items.push({
        id: 'psd2-pending-approval',
        label: t(
          `${n} ${n === 1 ? 'betaling' : 'betalinger'} venter på BankID-godkjenning`,
          `${n} ${n === 1 ? 'payment awaits' : 'payments await'} BankID approval`,
        ),
        meta: t('Klar til signering i banken', 'Ready to sign in bank'),
        value: String(n),
        href: '/organisasjon/#bankintegrasjon',
        tone: 'warn',
      });
    }
    if (psd2.expiring_consents.length > 0) {
      const first = psd2.expiring_consents[0];
      const days = first?.days_until_expiry;
      items.push({
        id: 'psd2-expiring-consent',
        label: t('Banksamtykke utløper snart', 'Bank consent expiring soon'),
        meta:
          first?.bank_name !== null && first?.bank_name !== undefined && first.bank_name !== ''
            ? t(`${first.bank_name} · forny med BankID`, `${first.bank_name} · renew with BankID`)
            : t('Forny tilkoblingen med BankID', 'Renew connection with BankID'),
        value: days !== null && days !== undefined && days >= 0 ? t(`${days} d`, `${days}d`) : null,
        href: '/organisasjon/#bankintegrasjon',
        tone: 'warn',
      });
    }
  }

  // 3. Overdue supplier invoices (unpaid AP).
  if (forecast !== null && parseOre(forecast.overdue_payables_total) > 0n) {
    const count = countOverdueByCategory(forecast, 'leverandorgjeld');
    items.push({
      id: 'overdue-payables',
      label:
        count > 0
          ? t(
              `${count} ${count === 1 ? 'forfalt leverandørfaktura' : 'forfalte leverandørfakturaer'}`,
              `${count} overdue supplier ${count === 1 ? 'invoice' : 'invoices'}`,
            )
          : t('Forfalte leverandørfakturaer', 'Overdue supplier invoices'),
      meta: t('Klar til betaling', 'Ready to pay'),
      value: kroner(forecast.overdue_payables_total),
      href: '/leverandorfaktura/',
      tone: 'warn',
    });
  }

  // 4. Unhandled documents in Innboks (EHF + email).
  if (typeof company.unbooked_incoming_count === 'number' && company.unbooked_incoming_count > 0) {
    const n = company.unbooked_incoming_count;
    items.push({
      id: 'unbooked-inbox',
      label: t(
        `${n} ${n === 1 ? 'ubehandlet bilag' : 'ubehandlede bilag'} i Innboks`,
        `${n} unhandled ${n === 1 ? 'document' : 'documents'} in Inbox`,
      ),
      meta: t('EHF og e-post venter på bokføring', 'EHF and email waiting to be posted'),
      value: String(n),
      href: '/innkommende/',
      tone: 'neutral',
    });
  }

  // 5. Completed PSD2 payments ready for 1-click booking.
  if (psd2 !== null && psd2.completed_unbooked_count > 0) {
    const n = psd2.completed_unbooked_count;
    items.push({
      id: 'psd2-completed-unbooked',
      label: t(
        `${n} ${n === 1 ? 'fullført bankbetaling' : 'fullførte bankbetalinger'} klar til bokføring`,
        `${n} completed bank ${n === 1 ? 'payment' : 'payments'} ready to post`,
      ),
      meta: t('Betalt i banken · bokfør med ett klikk', 'Paid in bank · post in one click'),
      value: String(n),
      href: '/organisasjon/#bankintegrasjon',
      tone: 'neutral',
    });
  }

  // 6. Unmatched bank lines.
  if (psd2 !== null && psd2.unmatched_bank_lines_count > 0) {
    const n = psd2.unmatched_bank_lines_count;
    items.push({
      id: 'psd2-unmatched-lines',
      label: t(
        `${n} ${n === 1 ? 'uavstemt banklinje' : 'uavstemte banklinjer'}`,
        `${n} unmatched bank ${n === 1 ? 'line' : 'lines'}`,
      ),
      meta: t('Avstem mot bilag eller før direkte', 'Match to vouchers or post directly'),
      value: String(n),
      href: '/bank/',
      tone: 'neutral',
    });
  }

  // 7. Overdue customer invoices (unpaid AR).
  if (forecast !== null && parseOre(forecast.overdue_receivables_total) > 0n) {
    const count = countOverdueByCategory(forecast, 'kundefordring');
    items.push({
      id: 'overdue-receivables',
      label:
        count > 0
          ? t(
              `${count} ${count === 1 ? 'forfalt kundefaktura' : 'forfalte kundefakturaer'}`,
              `${count} overdue customer ${count === 1 ? 'invoice' : 'invoices'}`,
            )
          : t('Forfalte kundefakturaer', 'Overdue customer invoices'),
      meta: t('Ikke registrert betalt ennå', 'Not recorded as paid yet'),
      value: kroner(forecast.overdue_receivables_total),
      href: '/faktura/',
      tone: 'neutral',
    });
  }

  // 8. Filed VAT return still open on 2740 (not yet recorded paid).
  if (summary !== null && !isPrivate && behind === null && parseOre(summary.vat_settled) !== 0n) {
    const settledOre = parseOre(summary.vat_settled);
    const absSettled = formatOre(settledOre < 0n ? -settledOre : settledOre);
    items.push({
      id: 'vat-settled-unpaid',
      label: t('Levert mva-melding ikke ført betalt', 'Filed VAT return not recorded paid'),
      meta:
        settledOre > 0n
          ? t('Registrer betalingen til Skatteetaten', 'Record the payment to Skatteetaten')
          : t('Registrer utbetalingen når den kommer', 'Record the refund when it arrives'),
      value: kroner(absSettled),
      href: '/mva/',
      tone: 'neutral',
    });
  }

  // 9. Soonest open statutory deadline within 14 days.
  if (frister !== null) {
    const imminent: Array<{ frist: Frist; days: number }> = [];
    for (const frist of frister.frister) {
      if (frist.is_overdue || frist.done === true) continue;
      const days = daysBetween(frist.deadline, frister.today);
      if (days >= 0 && days <= IMMINENT_DEADLINE_DAYS) {
        imminent.push({ frist, days });
      }
    }
    imminent.sort((a, b) => a.days - b.days);
    const nextImminent = imminent[0];
    if (nextImminent !== undefined) {
      const place = placeFor(nextImminent.frist);
      items.push({
        id: `imminent-frist-${nextImminent.frist.kind}-${nextImminent.frist.deadline}`,
        label: nextImminent.frist.label,
        meta: t(
          `Frist ${isoDate(nextImminent.frist.deadline)}`,
          `Due ${isoDate(nextImminent.frist.deadline)}`,
        ),
        value: formatDeadlineDistance(nextImminent.days),
        href: place?.href ?? '/frister/',
        tone: nextImminent.days <= 3 ? 'warn' : 'neutral',
      });
    }
  }

  const totalCount = items.length;
  const visibleItems = items.slice(0, MAX_VISIBLE_ACTIONS);
  const hasOver = items.some((item) => item.tone === 'over');
  const hasWarn = items.some((item) => item.tone === 'warn');

  const badgeTone: HubActionQueueModel['badgeTone'] =
    totalCount === 0 ? 'ok' : hasOver ? 'over' : hasWarn ? 'warn' : 'neutral';
  const badgeText =
    totalCount === 0
      ? t('Alt er ajour', 'All caught up')
      : t(
          `${totalCount} ${totalCount === 1 ? 'punkt' : 'punkter'}`,
          `${totalCount} ${totalCount === 1 ? 'item' : 'items'}`,
        );

  const canWriteLedger = canInCompany(company, 'ledger:write');
  const canWriteInvoices = canInCompany(company, 'invoices:write') || canWriteLedger;
  const footerLinks: HubLink[] = [];
  if (canWriteInvoices) {
    footerLinks.push({ label: t('Lag faktura →', 'Create invoice →'), href: '/faktura/' });
  }
  if (isPrivate) {
    if (canWriteLedger) {
      footerLinks.push({
        label: t('Registrer inntekt →', 'Record income →'),
        href: '/kontantstrom/?retning=inn',
      });
    }
  } else {
    footerLinks.push(
      { label: t('Innboks →', 'Inbox →'), href: '/innkommende/' },
      { label: t('Frister →', 'Deadlines →'), href: '/frister/' },
    );
  }

  return {
    items: visibleItems,
    totalCount,
    badgeText,
    badgeTone,
    emptyTitle: t('Ingen ventende oppgaver', 'No pending tasks'),
    emptyHint: isPrivate
      ? t(
          'Ingen forfalte fakturaer eller ventende oppgaver akkurat nå.',
          'No overdue invoices or pending tasks right now.',
        )
      : t(
          'Innboks, forfalte fakturaer og nærstående frister er ajour.',
          'Inbox, overdue invoices, and upcoming deadlines are up to date.',
        ),
    footerLinks,
  };
}

function buildFreeAfterVatMetric(
  baseCash: string,
  summary: Summary,
  isPrivate: boolean,
): HubBankMetric | null {
  if (isPrivate) return null;
  const behind = booksBehind(summary);
  if (behind !== null) {
    return {
      label: t('Etter anslått mva', 'After est. VAT'),
      value: '–',
      note: t(
        `Regnskapet slutter ${isoDate(behind.through)}`,
        `Books stop ${isoDate(behind.through)}`,
      ),
      tone: 'neutral',
    };
  }
  const vatOre = parseOre(summary.vat_position);
  if (vatOre <= 0n) return null;
  const freeOre = parseOre(baseCash) - vatOre;
  return {
    label: t('Etter anslått mva', 'After est. VAT'),
    value: kroner(formatOre(freeOre)),
    note: t(
      `Trekker fra ${kroner(summary.vat_position)} mva`,
      `Deducts ${kroner(summary.vat_position)} VAT`,
    ),
    tone: freeOre < 0n ? 'danger' : 'ok',
    href: '/mva/',
  };
}

function buildBooksThroughMetric(summary: Summary): HubBankMetric | null {
  if (summary.books_through === null) return null;
  return {
    label: t('Oppdatert til', 'Updated through'),
    value: isoDate(summary.books_through),
    note: t('Siste bokførte bilag', 'Latest posted voucher'),
    tone: 'neutral',
    href: '/bilag/',
  };
}

function buildPendingLiabilitiesMetric(summary: Summary): HubBankMetric | null {
  const payrollOre = parseOre(summary.payroll_payable ?? '0');
  const cardOre = parseOre(summary.credit_card_balance ?? '0');
  const posPayroll = payrollOre > 0n ? payrollOre : 0n;
  const posCard = cardOre > 0n ? cardOre : 0n;
  const pendingOre = posPayroll + posCard;
  if (pendingOre <= 0n) return null;
  const note =
    posPayroll > 0n && posCard > 0n
      ? t('Skyldig lønn/trekk og kredittkort', 'Payroll/tax and credit card payable')
      : posPayroll > 0n
        ? t('Skyldig lønn og skattetrekk', 'Payroll and withholding tax payable')
        : t('Ubetalt kredittkortgjeld', 'Unpaid credit card balance');
  return {
    label: t('Ikke betalt ut ennå', 'Not paid out yet'),
    value: kroner(formatOre(pendingOre)),
    note,
    tone: 'neutral',
  };
}

interface ConnectedBank {
  bookedTotal: string | null;
  availTotal: string | null;
  accounts: {
    name: string | null;
    number: string | null;
    syncedAt: string | null;
    currency: string;
    booked: string | null;
    available: string | null;
  }[];
  /** Whether any account comes over PSD2, which has its own setup page and sync button. */
  hasPsd2: boolean;
}

/** Every connected account: those over PSD2, and those from a direct bank connection. */
function connectedBank({ forecast, psd2 }: HubDataInput): ConnectedBank | null {
  const overPsd2 = psd2?.connected_accounts ?? [];
  const direct = (forecast?.live_bank_accounts ?? []).filter(
    (acct) => acct.connected_account_id === null,
  );
  if (overPsd2.length === 0 && direct.length === 0) return null;
  const totals =
    direct.length > 0
      ? { booked: forecast?.live_booked_total, available: forecast?.live_available_total }
      : { booked: psd2?.total_booked_nok, available: psd2?.total_available_nok };
  return {
    bookedTotal: totals.booked ?? null,
    availTotal: totals.available ?? null,
    accounts: [
      ...overPsd2.map((acct) => ({
        name: acct.name,
        number: acct.company_bank_account ?? acct.bban ?? acct.iban,
        syncedAt: acct.last_synced_at,
        currency: acct.balance_currency ?? acct.currency ?? 'NOK',
        booked: acct.booked_balance,
        available: acct.available_balance,
      })),
      ...direct.map((acct) => ({
        name: acct.name,
        number: acct.account,
        syncedAt: acct.last_synced_at,
        currency: acct.currency,
        booked: acct.booked_balance,
        available: acct.available_balance,
      })),
    ],
    hasPsd2: overPsd2.length > 0,
  };
}

/**
 * Build the right-hand bank/cash model: the balances from the bank when it is connected, or
 * booked GL bank/cash accounts for companies without bank integration.
 */
export function buildHubBankModel(input: HubDataInput): HubBankModel {
  const { company, summary, forecast } = input;
  const isPrivate = isPrivateCompany(company);
  const bank = connectedBank(input);

  if (bank !== null) {
    const { bookedTotal, availTotal } = bank;
    let subtitle = t('Tilkoblet bank', 'Connected bank');
    if (bookedTotal !== null && availTotal !== null) {
      subtitle =
        parseOre(bookedTotal) === parseOre(availTotal)
          ? t(`Totalt ${kroner(bookedTotal)}`, `Total ${kroner(bookedTotal)}`)
          : t(
              `Totalt ${kroner(bookedTotal)} · Disponibelt ${kroner(availTotal)}`,
              `Total ${kroner(bookedTotal)} · Available ${kroner(availTotal)}`,
            );
    } else if (bookedTotal !== null) {
      subtitle = t(`Totalt ${kroner(bookedTotal)}`, `Total ${kroner(bookedTotal)}`);
    } else if (availTotal !== null) {
      subtitle = t(`Disponibelt ${kroner(availTotal)}`, `Available ${kroner(availTotal)}`);
    }

    const accounts: HubBankAccountRow[] = bank.accounts.map((acct) => {
      const metaParts: string[] = [];
      if (acct.number !== null && acct.number !== '') {
        metaParts.push(kontonummer(acct.number));
      }
      metaParts.push(
        acct.syncedAt !== null
          ? t(`Synkronisert ${isoDate(acct.syncedAt)}`, `Synced ${isoDate(acct.syncedAt)}`)
          : t('Ikke synkronisert ennå', 'Not synced yet'),
      );

      let primaryBalance = '–';
      let secondaryBalance: string | null = null;
      if (acct.booked !== null && acct.available !== null) {
        primaryBalance = formatPsd2AccountAmount(acct.booked, acct.currency);
        if (parseOre(acct.booked) !== parseOre(acct.available)) {
          secondaryBalance = t(
            `Disponibelt ${formatPsd2AccountAmount(acct.available, acct.currency)}`,
            `Available ${formatPsd2AccountAmount(acct.available, acct.currency)}`,
          );
        }
      } else if (acct.booked !== null) {
        primaryBalance = formatPsd2AccountAmount(acct.booked, acct.currency);
      } else if (acct.available !== null) {
        primaryBalance = formatPsd2AccountAmount(acct.available, acct.currency);
        secondaryBalance = t('Disponibelt', 'Available');
      }

      return {
        name: acct.name ?? t('Bankkonto', 'Bank account'),
        meta: metaParts.join(' · '),
        primaryBalance,
        secondaryBalance,
      };
    });

    const metrics: HubBankMetric[] = [];
    if (forecast?.gl_vs_live_bank_diff !== null && forecast?.gl_vs_live_bank_diff !== undefined) {
      const diffOre = parseOre(forecast.gl_vs_live_bank_diff);
      if (diffOre === 0n) {
        metrics.push({
          label: t('Mot regnskapet', 'Compared to books'),
          value: t('Avstemt', 'Matched'),
          note: t('Stemmer med bokført bank', 'Matches booked bank'),
          tone: 'ok',
        });
      } else {
        const absDiff = formatOre(diffOre < 0n ? -diffOre : diffOre);
        metrics.push({
          label: t('Avvik mot regnskapet', 'Diff vs. books'),
          value: kroner(absDiff),
          note:
            forecast.gl_opening_balance !== undefined
              ? t(
                  `Bokført: ${kroner(forecast.gl_opening_balance)}`,
                  `Booked: ${kroner(forecast.gl_opening_balance)}`,
                )
              : null,
          tone: 'warn',
          href: '/bank/',
        });
      }
    } else if (summary !== null) {
      metrics.push({
        label: t('Bokført i regnskapet', 'Booked in accounts'),
        value: kroner(summary.cash_position),
        note: t('Samlet bank og kasse', 'Total bank and cash'),
        tone: 'neutral',
        href: '/bank/',
      });
    }

    const baseBank = availTotal ?? bookedTotal;
    const vatMetric =
      baseBank !== null && summary !== null
        ? buildFreeAfterVatMetric(baseBank, summary, isPrivate)
        : null;
    if (vatMetric !== null) {
      metrics.push(vatMetric);
    } else if (summary !== null) {
      const pending = buildPendingLiabilitiesMetric(summary);
      if (pending !== null) {
        metrics.push(pending);
      } else {
        const through = buildBooksThroughMetric(summary);
        if (through !== null) metrics.push(through);
      }
    }

    return {
      mode: 'live',
      title: t('Bank i sanntid', 'Live bank'),
      subtitle,
      showSyncButton: bank.hasPsd2 && canInCompany(company, 'ledger:write'),
      headerLink: {
        label: t('Oppsett →', 'Setup →'),
        href: bank.hasPsd2 ? '/organisasjon/#bankintegrasjon' : '/organisasjon/#tilkoblinger',
      },
      accounts,
      metrics,
      footerLinks: [
        { label: t('Bankavstemming →', 'Bank reconciliation →'), href: '/bank/' },
        { label: t('Betalinger →', 'Payments →'), href: '/betalinger/' },
      ],
    };
  }

  // Booked GL fallback for companies without a connected bank.
  const behind = summary !== null ? booksBehind(summary) : null;
  let subtitle = t('Bokført i regnskapet', 'Booked in your accounts');
  if (summary !== null) {
    subtitle =
      behind !== null
        ? t(`Bokført per ${isoDate(behind.through)}`, `Booked as of ${isoDate(behind.through)}`)
        : t(`Totalt bokført ${kroner(summary.cash_position)}`, `Total booked ${kroner(summary.cash_position)}`);
  }

  const accounts: HubBankAccountRow[] = [];
  if (forecast !== null && forecast.cash_accounts.length > 0) {
    const nonZero = forecast.cash_accounts.filter((acct) => parseOre(acct.balance) !== 0n);
    const chosen = (nonZero.length > 0 ? nonZero : forecast.cash_accounts).slice(
      0,
      MAX_BOOKED_ACCOUNTS,
    );
    for (const acct of chosen) {
      accounts.push({
        name: acct.description,
        meta: t(`Konto ${acct.account_number}`, `Account ${acct.account_number}`),
        primaryBalance: kroner(acct.balance),
        secondaryBalance: null,
      });
    }
  } else if (summary !== null) {
    accounts.push({
      name: t('Bankinnskudd og kasse', 'Bank deposits and cash'),
      meta: t('Samlet bokført saldo', 'Combined booked balance'),
      primaryBalance: kroner(summary.cash_position),
      secondaryBalance: null,
    });
  }

  const metrics: HubBankMetric[] = [];
  const vatMetric =
    summary !== null ? buildFreeAfterVatMetric(summary.cash_position, summary, isPrivate) : null;
  const pendingMetric = summary !== null ? buildPendingLiabilitiesMetric(summary) : null;
  const throughMetric = summary !== null ? buildBooksThroughMetric(summary) : null;

  if (vatMetric !== null) {
    metrics.push(vatMetric);
  }
  if (pendingMetric !== null && metrics.length < 2) {
    metrics.push(pendingMetric);
  }
  if (throughMetric !== null && metrics.length < 2) {
    metrics.push(throughMetric);
  }
  if (metrics.length === 0 && forecast !== null) {
    metrics.push({
      label: t('Forventet inn / ut', 'Expected in / out'),
      value: formatSignedKroner(forecast.total_inflows),
      note: t(`Ut: ${kroner(forecast.total_outflows)}`, `Out: ${kroner(forecast.total_outflows)}`),
      tone: 'neutral',
      href: '/likviditet/',
    });
  } else if (metrics.length === 0 && summary !== null) {
    metrics.push({
      label: t('Bokført saldo', 'Booked balance'),
      value: kroner(summary.cash_position),
      note: t('Samlet bank og kasse', 'Total bank and cash'),
      tone: 'neutral',
    });
  }

  const footerLinks: HubLink[] = [];
  if (canInCompany(company, 'ledger:write')) {
    footerLinks.push({
      label: t('Last opp kontoutskrift →', 'Upload bank statement →'),
      href: '/bank/',
    });
  }
  if (!isPrivate) {
    footerLinks.push({ label: t('Betalinger →', 'Payments →'), href: '/betalinger/' });
    if (!isTestCompany(company) && canInCompany(company, 'organization:manage')) {
      footerLinks.push({
        label: t('Koble til bank →', 'Connect bank →'),
        href: '/organisasjon/#bankintegrasjon',
      });
    }
  }

  return {
    mode: 'booked',
    title: t('Bank og kasse', 'Bank and cash'),
    subtitle,
    showSyncButton: false,
    headerLink: { label: t('Bankavstemming →', 'Bank reconciliation →'), href: '/bank/' },
    accounts,
    metrics,
    footerLinks,
  };
}
