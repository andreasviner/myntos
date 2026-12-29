/**
 * Overview KPI, books-behind, recent cash-flow, and SAF-T import invite
 * renderers extracted from `src/pages/index.astro`.
 */
import { formatOreBigInt, parseOreBigInt } from './amount';
import {
  listSaftImports,
  type CashFlowEntry,
  type Company,
  type Summary,
} from './api';
import { foldCorrections, foldNote } from './corrections';
import { isImportInviteDismissed } from './dashboard_onboarding';
import { el, show } from './dom';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import { booksBehind, type BooksBehind } from './regnskap';
import { currentImport, isWorking } from './saftimport';
import { canInCompany, isTestCompany } from './session';

function text(value: string): Text {
  return document.createTextNode(value);
}

function cell(value: string, className?: string): HTMLTableCellElement {
  const td = document.createElement('td');
  if (className !== undefined) td.className = className;
  td.append(text(value));
  return td;
}

export function renderBooksBehind(
  summary: Summary,
  behind: BooksBehind | null,
  company: Company | null | undefined,
): void {
  show(el('#books-stop'), behind !== null);
  if (behind === null) return;
  const year = summary.financial_year;
  const through = isoDate(behind.through);
  el('#books-stop-title').textContent = behind.emptyYear
    ? t(`Ingenting er ført i ${year} ennå`, `Nothing is posted in ${year} yet`)
    : t(`Regnskapet er ført til ${through}`, `The books stop at ${through}`);
  el('#books-stop-text').textContent = behind.emptyYear
    ? t(
        `Regnskapet i Myntos går til ${through}, så tallene for ${year} står på null. Merverdiavgiften kan ikke regnes ut for i dag, fordi det som er levert og betalt siden ikke er ført. Hent resten fra det gamle programmet, eller registrer betalingene og les inn kontoutskriften under Bankavstemming.`,
        `The books in Myntos run through ${through}, so the ${year} figures are zero. Current VAT cannot be calculated because filings and payments since then have not been posted. Import the rest from your previous program, or record payments and upload a bank statement under Bank reconciliation.`,
      )
    : t(
        `Det er ikke ført noe etter ${through}, og fristen for mva-terminen da er passert. Merverdiavgiften kan ikke regnes ut for i dag, fordi det som er levert og betalt siden ikke er ført. Hent resten fra det gamle programmet, eller registrer betalingene og les inn kontoutskriften under Bankavstemming.`,
        `Nothing has been posted after ${through}, and the VAT deadline for that period has passed. Current VAT cannot be calculated because filings and payments since then have not been posted. Import the rest from your previous program, or record payments and upload a bank statement under Bank reconciliation.`,
      );
  show(
    el('#books-stop-import'),
    company !== null && company !== undefined && canInCompany(company, 'ledger:write'),
  );
}

export function renderHomeSummary(
  summary: Summary,
  activeCompany: Company | null,
): void {
  el('#stat-in').textContent = kroner(summary.total_in);
  el('#stat-out').textContent = kroner(summary.total_out);

  const outNote = el('#stat-out-note');
  const payrollOre = parseOreBigInt(summary.payroll_payable ?? '0');
  const cardOre = parseOreBigInt(summary.credit_card_balance ?? '0');
  const pendingParts: string[] = [];
  if (payrollOre > 0n && summary.payroll_payable !== undefined) {
    pendingParts.push(
      t(
        `${kroner(summary.payroll_payable)} skyldig lønn/trekk`,
        `${kroner(summary.payroll_payable)} unpaid payroll/tax`,
      ),
    );
  }
  if (cardOre > 0n) {
    pendingParts.push(
      t(
        `${kroner(summary.credit_card_balance)} kredittkort`,
        `${kroner(summary.credit_card_balance)} credit card`,
      ),
    );
  }
  if (pendingParts.length > 0) {
    outNote.textContent = t(
      `Fra bank/kasse · ikke betalt ut ennå: ${pendingParts.join(', ')}`,
      `Bank/cash only · not paid out yet: ${pendingParts.join(', ')}`,
    );
    show(outNote, true);
  } else {
    outNote.textContent = '';
    show(outNote, false);
  }

  const net = el('#stat-net');
  net.textContent = kroner(summary.net);
  net.className = `stat-value ${parseOreBigInt(summary.net) < 0n ? 'amount-out' : 'amount-in'}`;
  el('#stat-count').textContent =
    `${summary.entry_count} ${summary.entry_count === 1 ? 'føring' : 'føringer'} i ${summary.financial_year}`;

  const vatCell = el('#ledger-cell-vat');
  const vatLink = el<HTMLAnchorElement>('#ledger-vat-link');
  const isPrivate = activeCompany?.is_private === true || activeCompany?.orgnr === null;
  const vatOre = parseOreBigInt(summary.vat_position);
  const behind = booksBehind(summary);
  const vatValue = el('#stat-vat');
  const settledOre = parseOreBigInt(summary.vat_settled);
  const settledAbs = formatOreBigInt(settledOre < 0n ? -settledOre : settledOre);
  if (isPrivate) {
    show(vatCell, false);
  } else if (
    activeCompany !== null &&
    !activeCompany.vat_registered &&
    behind === null &&
    vatOre === 0n &&
    settledOre === 0n
  ) {
    show(vatCell, true);
    vatValue.dataset.stale = 'true';
    vatValue.textContent = '–';
    el('#stat-vat-note').textContent = t('Ikke mva-registrert', 'Not VAT registered');
    vatLink.href = '/mva-registrering/';
    vatLink.textContent = t('Mva-registrering →', 'VAT registration →');
  } else {
    show(vatCell, true);
    vatLink.href = '/mva/';
    vatLink.textContent = t('Mva-meldingen →', 'VAT return →');
    vatValue.dataset.stale = String(behind !== null);
    if (behind !== null) {
      vatValue.textContent = '–';
      el('#stat-vat-note').textContent = `ikke kjent: regnskapet slutter ${isoDate(behind.through)}`;
    } else {
      vatValue.textContent = kroner(summary.vat_position);
      const vatBase =
        vatOre >= 0n
          ? t('anslått å betale', 'estimated to pay')
          : t('anslått til gode', 'estimated refund');
      el('#stat-vat-note').textContent =
        vatBase +
        (settledOre !== 0n && vatOre !== 0n
          ? t(
              `, herav ${kroner(settledAbs)} levert og ikke ført betalt`,
              `, of which ${kroner(settledAbs)} is filed and not yet recorded paid`,
            )
          : '');
    }
  }
  renderBooksBehind(summary, behind, activeCompany);

  const body = el<HTMLTableSectionElement>('#by-type');
  body.replaceChildren();
  for (const item of summary.by_type.slice(0, 8)) {
    const row = document.createElement('tr');
    const label = document.createElement('td');
    const wrap = document.createElement('span');
    wrap.className = 'by-type-cell';
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.dataset.direction = item.direction;
    badge.append(text(item.direction === 'inn' ? 'Inn' : 'Ut'));
    const name = document.createElement('span');
    name.className = 'by-type-name';
    name.append(text(item.type_label ?? item.type_code ?? 'Ukjent'));
    wrap.append(badge, name);
    label.append(wrap);
    row.append(label, cell(String(item.count), 'num'), cell(kroner(item.total), 'num'));
    body.append(row);
  }
  show(el('#by-type-empty'), summary.by_type.length === 0);
}

export function renderHomeRecent(entries: CashFlowEntry[]): void {
  const rows = foldCorrections(entries);
  const body = el<HTMLTableSectionElement>('#recent');
  body.replaceChildren();
  for (const { lead, history } of rows) {
    const row = document.createElement('tr');
    row.dataset.reversed = String(lead.reversed_by_id !== null);

    const what = cell(lead.description);
    const note = foldNote({ lead, history });
    if (note !== null) {
      const line = document.createElement('span');
      line.className = 'fold-note';
      line.textContent = note;
      what.append(line);
    }

    row.append(
      cell(isoDate(lead.occurred_on)),
      what,
      cell(lead.type_label ?? '–'),
      cell(
        kroner(lead.gross_amount),
        `num ${lead.direction === 'inn' ? 'amount-in' : 'amount-out'}`,
      ),
    );
    body.append(row);
  }
  show(el('#recent-empty'), rows.length === 0);
}

export function renderHomeImportInvite(
  imports: Awaited<ReturnType<typeof listSaftImports>>,
  activeCompany: Company | null,
  firstRunVisible: boolean,
): void {
  const job = currentImport(imports);
  const card = el('#start-import');
  const title = el('#start-import-title');
  const copy = el('#start-import-text');
  const link = el<HTMLAnchorElement>('#start-import-link');
  const dismissBtn = el<HTMLButtonElement>('#start-import-dismiss');
  const canWrite =
    activeCompany !== null && canInCompany(activeCompany, 'ledger:write');
  if (!canWrite) {
    show(dismissBtn, false);
    show(card, false);
    return;
  }
  if (job === null) {
    const hideInvite =
      firstRunVisible ||
      activeCompany.is_private === true ||
      activeCompany.orgnr === null ||
      isTestCompany(activeCompany) ||
      isImportInviteDismissed(activeCompany.id);
    show(dismissBtn, !hideInvite);
    show(card, !hideInvite);
    return;
  }
  show(dismissBtn, false);
  if (job.status === 'posted') {
    show(card, false);
    return;
  }
  if (isWorking(job)) {
    title.textContent =
      job.status === 'posting' ? 'Myntos fører regnskapet' : 'Myntos leser SAF-T-filene';
    copy.textContent = `${job.step ?? 'Arbeidet pågår.'} Det skjer på serveren; du kan gjøre noe annet imens.`;
    link.textContent = 'Se innlesingen';
  } else if (job.status === 'ready') {
    title.textContent = 'SAF-T-filene er lest';
    copy.textContent = 'Se over hva som blir ført, og før det når du er klar.';
    link.textContent = 'Se over og før';
  } else {
    title.textContent = 'SAF-T-filene kunne ikke leses';
    copy.textContent = job.error ?? 'Last dem opp på nytt.';
    link.textContent = 'Se hva som gikk galt';
  }
  show(card, true);
}
