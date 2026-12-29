/**
 * Period detail renderers for `/mva/`: lines, blockers, elsewhere section,
 * deterministic reconciliation findings, review panel, and filing history.
 *
 * Extracted from `mva.astro` to keep the page module modular and keep all
 * zero-amount / sign checks consistent via `isZeroAmount` and `owes`.
 */

import {
  mvaDocumentPath,
  mvaFiledXmlPath,
  type Company,
  type GovernmentLoginStatus,
  type MvaFiling,
  type MvaFilingStatus,
  type MvaPeriod,
  type MvaReconciliationCheck,
} from '../api';
import { el, setStatus, show } from '../dom';
import { createDownloadButton, downloadCompanyBlob } from '../faktura/downloads';
import { formatDecimalInput, isoDate, kroner, orgnummer, todayIso } from '../format';
import { t } from '../i18n';
import { isPositiveAmount } from '../meldinger';
import {
  elsewhereDefaultFiledOn,
  isMvaPausedWithFindings,
  isZeroAmount,
  mvaXmlFilename,
  reconciliationActionLink,
  reconciliationMeta,
  reconciliationSeverityLabel,
  reconciliationSummary,
  shouldOfferMvaPaymentLink,
  shouldShowElsewhereUnmatchedPaymentNote,
} from '../mva';
import { openPsd2PayDialog, type Psd2PaymentReadiness } from '../psd2_pay_flow';
import { canInCompany } from '../session';
import { errorText } from '../submission';
import { cell, owes, unsigned } from './altinn_and_lookups';

export const STATUS_TEXT: Record<MvaFilingStatus, string> = {
  validert: 'Kontrollert, ikke sendt',
  avvist: 'Avvist i kontrollen',
  sendt: 'Sendt, venter på kvittering',
  mottatt: 'Sendt og mottatt',
  feilet: 'Stoppet underveis',
  annet_program: 'Sendt fra et annet program',
  opphevet: 'Merking angret',
};

export const STATUS_TONE: Partial<Record<MvaFilingStatus, string>> = {
  mottatt: 'ok',
  sendt: 'ok',
  annet_program: 'ok',
  avvist: 'error',
  feilet: 'error',
};

const DOCUMENT_TEXT: Record<string, string> = {
  kvittering: 'Kvittering (PDF)',
  betalingsinformasjon: 'Betalingsinformasjon',
  valideringsresultat: 'Kontrollresultat',
};

export function mvaBadge(text: string, tone?: string, title?: string): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = 'badge';
  span.textContent = text;
  if (tone !== undefined) span.dataset.tone = tone;
  if (title !== undefined) span.title = title;
  return span;
}

function dateTime(value: string): string {
  return new Date(value).toLocaleString('nb-NO', { dateStyle: 'medium', timeStyle: 'short' });
}

/** Sendt fra Myntos, og regnskapet sier fortsatt det samme: ingenting nytt å sende. */
export function filedAsItStands(current: MvaPeriod): boolean {
  const filed = current.filings.find(
    (filing) => filing.status === 'sendt' || filing.status === 'mottatt',
  );
  return filed !== undefined && !current.changed_since_filed;
}

export function renderLines(current: MvaPeriod): void {
  const body = el<HTMLTableSectionElement>('#lines');
  body.replaceChildren();
  for (const line of current.lines) {
    const tr = document.createElement('tr');
    const what = cell(line.description);
    if (line.side === 'inngaaende') {
      const note = document.createElement('span');
      note.className = 'muted';
      note.textContent = ' (fradrag)';
      what.append(note);
    }
    tr.append(
      cell(line.mva_kode),
      what,
      cell(line.grunnlag === null ? '' : kroner(line.grunnlag), 'num'),
      cell(line.sats_percent === null ? '' : `${formatDecimalInput(line.sats_percent)} %`, 'num'),
      cell(kroner(line.merverdiavgift), 'num'),
    );
    body.append(tr);
  }
  show(el('#lines-empty'), current.lines.length === 0);
  el('#total-out').textContent = kroner(current.output_vat);
  el('#total-in').textContent = kroner(current.input_vat);
  el('#total-label').textContent = owes(current.fastsatt_merverdiavgift) ? 'Å betale' : 'Til gode';
  el('#total').textContent = unsigned(current.fastsatt_merverdiavgift);
}

export function renderBlockers(current: MvaPeriod): void {
  const list = el<HTMLUListElement>('#blockers');
  list.replaceChildren(
    ...current.blockers.map((blocker) => {
      const item = document.createElement('li');
      item.textContent = blocker.message;
      return item;
    }),
  );
  show(list, current.blockers.length > 0);
  show(el('#changed'), current.changed_since_filed);
  const difference = current.reconciliation.difference;
  const unreconciled = !isZeroAmount(difference);
  show(el('#unreconciled'), unreconciled);
  if (unreconciled) {
    setStatus(
      el('#unreconciled'),
      `Meldingen og mva-kontoene 2700 og 2710 er ikke enige: de skiller seg med ${unsigned(difference)}. ` +
        'Noe er ført på en mva-konto uten mva-kode. Finn bilaget før meldingen sendes.',
    );
  }
}

export function renderElsewhere(
  current: MvaPeriod,
  ctx: {
    naeringerCount: number;
    settlementAccountBalance: string;
    mayWrite: boolean;
    elsewhereForm: HTMLFormElement;
  },
): void {
  const marked = current.filed_elsewhere;
  const isClosedYear = current.year_closed === true;
  const currentSettlementBalance = current.settlement_account_balance ?? ctx.settlementAccountBalance;
  show(el('#elsewhere'), marked !== null);
  show(el('#overdue'), current.is_overdue);
  show(el('#period-shared-costs'), ctx.naeringerCount > 1);
  if (marked !== null && marked.elsewhere !== null) {
    const detail = marked.elsewhere;
    el('#elsewhere-text').textContent =
      `Merket som sendt fra et annet program ${isoDate(detail.filed_on)}` +
      (detail.amount === null
        ? '.'
        : `, ${unsigned(detail.amount)} ${owes(detail.amount) ? 'å betale' : 'til gode'}.`) +
      ' Myntos kontrollerer og sender ikke terminen mens merkingen står.';
    if (detail.difference === null) {
      el('#elsewhere-compare').textContent =
        'Uten beløp kan Myntos ikke sammenligne med det det andre programmet sendte.';
    } else if (detail.agrees) {
      el('#elsewhere-compare').textContent = 'Myntos kommer til det samme for terminen.';
    } else if (isClosedYear) {
      const dirNb = owes(current.fastsatt_merverdiavgift) ? 'å betale' : 'til gode';
      const dirEn = owes(current.fastsatt_merverdiavgift) ? 'payable' : 'refundable';
      const diffDirNb = owes(detail.difference) ? 'mer' : 'mindre';
      const diffDirEn = owes(detail.difference) ? 'more' : 'less';
      el('#elsewhere-compare').textContent = t(
        `Myntos beregner ${unsigned(current.fastsatt_merverdiavgift)} ${dirNb} ut fra importerte bilag med mva-kode (${unsigned(detail.difference)} ${diffDirNb} enn beløpet som ble levert). ` +
          'Fordi regnskapsåret er avsluttet, er dette kun til oversikt og påvirker ikke saldoene. ' +
          'Typiske årsaker er manuelle korreksjoner rett på 2700 eller 2710 uten mva-kode, eller bilag ført etter at meldingen ble levert (ikke manglende betaling).',
        `Myntos calculates ${unsigned(current.fastsatt_merverdiavgift)} ${dirEn} from imported VAT-coded vouchers (${unsigned(detail.difference)} ${diffDirEn} than the filed amount). ` +
          'Because this financial year is closed, this is informational only and does not affect your balances. ' +
          'Typical causes are manual adjustments posted directly to 2700 or 2710 without a VAT code, or vouchers dated after filing (not missing payments).',
      );
    } else {
      const dirNb = owes(current.fastsatt_merverdiavgift) ? 'å betale' : 'til gode';
      const dirEn = owes(current.fastsatt_merverdiavgift) ? 'payable' : 'refundable';
      const diffDirNb = owes(detail.difference) ? 'mer' : 'mindre';
      const diffDirEn = owes(detail.difference) ? 'more' : 'less';
      el('#elsewhere-compare').textContent = t(
        `Myntos kommer til ${unsigned(current.fastsatt_merverdiavgift)} ${dirNb}, ${unsigned(detail.difference)} ${diffDirNb} enn det som ble sendt. ` +
          'Se etter bilag som mangler mva-kode eller er ført ulikt i de to programmene (betalinger på 2740 påvirker ikke denne sammenligningen).',
        `Myntos calculates ${unsigned(current.fastsatt_merverdiavgift)} ${dirEn}, ${unsigned(detail.difference)} ${diffDirEn} than what was filed. ` +
          'Look for vouchers missing a VAT code or posted differently between the two programs (payments on 2740 do not affect this comparison).',
      );
    }
    const settlementNote = el('#elsewhere-settlement');
    const showUnmatchedNote = shouldShowElsewhereUnmatchedPaymentNote({
      filedElsewhere: true,
      paidBy: marked.paid_by,
      unpaid: marked.unpaid,
      yearClosed: isClosedYear,
      settlementAccountBalance: currentSettlementBalance,
    });
    if (marked.paid_by !== null) {
      const owing = owes(detail.amount ?? marked.fastsatt_merverdiavgift);
      settlementNote.textContent =
        `${owing ? 'Betalt' : 'Tilbakebetalt'} ${isoDate(marked.paid_by.date)}, ` +
        `bilag ${marked.paid_by.voucher_no}.`;
      show(settlementNote, true);
    } else if (showUnmatchedNote) {
      settlementNote.textContent = t(
        'Ingen enkeltbetaling på konto 2740 ble matchet automatisk for denne terminen. Hvis mva allerede er betalt og saldoen på 2740 stemmer, trenger du ikke å føre noe mer.',
        'No single payment voucher on account 2740 was automatically matched for this period. If VAT is already paid and your 2740 balance is correct, you do not need to record anything further.',
      );
      show(settlementNote, true);
    } else if (marked.settlement_voucher_id !== null) {
      if (marked.settlement_reversed === true) {
        settlementNote.textContent = marked.reversal_voucher_no
          ? t(
              `Mva-oppgjøret for terminen er reversert (bilag ${marked.reversal_voucher_no}).`,
              `The VAT settlement for this period has been reversed (voucher ${marked.reversal_voucher_no}).`,
            )
          : t(
              'Mva-oppgjøret for terminen er reversert i regnskapet.',
              'The VAT settlement for this period has been reversed in the ledger.',
            );
      } else {
        settlementNote.textContent = marked.settlement_voucher_no
          ? t(
              `Mva-oppgjøret for terminen er bokført som bilag ${marked.settlement_voucher_no}.`,
              `The VAT settlement for this period is posted as voucher ${marked.settlement_voucher_no}.`,
            )
          : t(
              'Mva-oppgjøret for terminen er bokført i regnskapet.',
              'The VAT settlement for this period has been posted to the ledger.',
            );
      }
      show(settlementNote, true);
    } else if (detail.voucher_id !== null) {
      settlementNote.textContent = 'Koblet til importert mva-oppgjør fra tidligere program.';
      show(settlementNote, true);
    } else {
      show(settlementNote, false);
    }
    const payLink = el<HTMLAnchorElement>('#elsewhere-pay');
    const canPay = shouldOfferMvaPaymentLink({
      filedId: marked.id,
      unpaid: marked.unpaid,
      filedElsewhere: true,
      mayWrite: ctx.mayWrite,
      yearClosed: isClosedYear,
      settlementAccountBalance: currentSettlementBalance,
    });
    if (canPay && marked.unpaid !== null) {
      payLink.href = `/kontantstrom/?mva=${marked.id}`;
      payLink.textContent = owes(marked.unpaid) ? 'Før betalingen' : 'Før tilbakebetalingen';
    }
    show(payLink, canPay);
    const undo = el<HTMLButtonElement>('#elsewhere-undo');
    undo.dataset.filing = String(marked.id);
    show(undo, ctx.mayWrite);
  }
  const filed = current.filings.some(
    (filing) => filing.status === 'sendt' || filing.status === 'mottatt',
  );
  const offerMark =
    marked === null &&
    !filed &&
    ctx.mayWrite &&
    !current.blockers.some((b) => b.code === 'period_not_over');
  show(el('#elsewhere-mark'), offerMark);
  if (!offerMark) return;
  const proposal = current.elsewhere_proposal;
  const proposalText = el('#elsewhere-proposal');
  show(proposalText, proposal !== null);
  const fields = ctx.elsewhereForm.elements;
  const today = todayIso();
  (fields.namedItem('filed_on') as HTMLInputElement).value = elsewhereDefaultFiledOn(current, today);
  (fields.namedItem('amount') as HTMLInputElement).value = proposal?.amount ?? '';
  (fields.namedItem('voucher_id') as HTMLInputElement).value =
    proposal === null ? '' : String(proposal.voucher_id);
  const bookSettlementBox = el<HTMLInputElement>('#elsewhere-book-settlement');
  const offerSettlement = proposal === null && !isClosedYear;
  show(el('#elsewhere-book-settlement-wrap'), offerSettlement);
  bookSettlementBox.checked = offerSettlement && current.lines.length > 0;
  el<HTMLDetailsElement>('#elsewhere-details').open = proposal !== null;
  if (proposal !== null) {
    const oweNb = owes(proposal.amount) ? 'å betale' : 'til gode';
    const oweEn = owes(proposal.amount) ? 'payable' : 'refundable';
    proposalText.textContent = t(
      `Det forrige programmet førte et mva-oppgjør for terminen (bilag ${proposal.voucher_no}, ${isoDate(proposal.date)}): utgående ${kroner(proposal.output_vat)}, inngående ${kroner(proposal.input_vat)}, ${unsigned(proposal.amount)} ${oweNb}. ${
        proposal.matches
          ? 'Det stemmer med Myntos. Ble terminen sendt derfra, merk den.'
          : 'Det stemmer ikke helt med Myntos. Ble terminen sendt derfra, merk den, og se på forskjellen.'
      }`,
      `The previous program posted a VAT settlement for this period (voucher ${proposal.voucher_no}, ${isoDate(proposal.date)}): output ${kroner(proposal.output_vat)}, input ${kroner(proposal.input_vat)}, ${unsigned(proposal.amount)} ${oweEn}. ${
        proposal.matches
          ? 'This matches Myntos. If the return was filed there, mark it.'
          : 'This differs slightly from Myntos. If the return was filed there, mark it and review the difference.'
      }`,
    );
  }
}

function findingsList(target: HTMLElement, filing: MvaFiling): void {
  target.replaceChildren(
    ...filing.findings.map((finding) => {
      const item = document.createElement('li');
      const code = finding.mva_kode !== null ? `Kode ${finding.mva_kode}: ` : '';
      item.textContent =
        `${code}${finding.melding}` + (finding.detaljer ? ` (${finding.detaljer})` : '');
      return item;
    }),
  );
  show(target, filing.findings.length > 0);
}

export function renderReview(
  current: MvaPeriod,
  ctx: {
    company: Company;
    mayWrite: boolean;
    pausedSubmissionFilingId: number | null;
    confirmBox: HTMLInputElement;
    submitButton: HTMLButtonElement;
  },
): void {
  const latest = current.filings[0];
  const review = el('#review');
  const ready =
    latest !== undefined &&
    latest.status === 'validert' &&
    latest.matches_ledger === true &&
    !filedAsItStands(current) &&
    ctx.mayWrite;
  show(review, ready || (latest !== undefined && latest.status === 'avvist'));
  delete review.dataset.paused;
  if (latest === undefined) return;
  findingsList(el('#review-findings'), latest);
  const verdict = el('#review-verdict');
  if (latest.status === 'avvist') {
    verdict.textContent =
      'Skatteetaten ville avvist denne meldingen. Rett det kontrollen peker på, og kontroller på nytt.';
    show(ctx.confirmBox.parentElement as HTMLElement, false);
    show(ctx.submitButton, false);
    return;
  }
  if (!ready) return;
  const pausedByDirectSend =
    ctx.pausedSubmissionFilingId === latest.id || isMvaPausedWithFindings(latest);
  if (pausedByDirectSend) {
    review.dataset.paused = 'true';
  }
  verdict.textContent =
    ctx.pausedSubmissionFilingId === latest.id
      ? `Innsendingen ble satt på pause fordi Skatteetaten ga merknader (${latest.validation_status}). ` +
        'Ingenting er sendt inn ennå. Se over funnene under, legg eventuelt til en merknad og kontroller på nytt, ' +
        'eller bekreft under hvis du likevel vil sende meldingen.'
      : latest.validation_status === 'ingen avvik' && latest.findings.length === 0
        ? 'Skatteetaten fant ingenting å utsette på meldingen.'
        : `Skatteetaten sier «${latest.validation_status}». Meldingen kan sendes, men den kan bli fulgt opp.`;
  const amount = `${unsigned(latest.fastsatt_merverdiavgift)} ${owes(latest.fastsatt_merverdiavgift) ? 'å betale' : 'til gode'}`;
  const orgPart = ctx.company.orgnr ? ` (${orgnummer(ctx.company.orgnr)})` : '';
  el('#confirm-text').textContent =
    `Jeg har gått gjennom meldingen og vil sende den inn for ${ctx.company.name}${orgPart}, ` +
    `${latest.period_label}: ${amount}.`;
  ctx.confirmBox.checked = false;
  show(ctx.confirmBox.parentElement as HTMLElement, true);
  show(ctx.submitButton, true);
  ctx.submitButton.textContent = `Send inn mva-meldingen (${amount})`;
  ctx.submitButton.disabled = true;
  ctx.submitButton.dataset.filing = String(latest.id);
  ctx.submitButton.dataset.amount = latest.fastsatt_merverdiavgift;
}

export function renderHistory(
  current: MvaPeriod,
  ctx: {
    company: Company;
    mayWrite: boolean;
    mayManage: boolean;
    government: GovernmentLoginStatus;
    psd2Readiness: Psd2PaymentReadiness;
    settlementAccountBalance: string;
    statusEl?: HTMLElement | null;
    onFetchReceipt: (filing: MvaFiling, button: HTMLButtonElement) => void;
  },
): void {
  const list = el<HTMLOListElement>('#filings');
  list.replaceChildren();
  for (const filing of current.filings) {
    const item = document.createElement('li');
    const head = document.createElement('div');
    head.className = 'filing-head';
    const amount = document.createElement('strong');
    amount.textContent = `${unsigned(filing.fastsatt_merverdiavgift)} ${owes(filing.fastsatt_merverdiavgift) ? 'å betale' : 'til gode'}`;
    head.append(mvaBadge(STATUS_TEXT[filing.status], STATUS_TONE[filing.status]), amount);
    item.append(head);

    const meta = document.createElement('p');
    meta.className = 'filing-meta muted';
    const marked = filing.elsewhere !== null;
    const parts = [
      marked && filing.elsewhere !== null
        ? `Sendt fra et annet program ${isoDate(filing.elsewhere.filed_on)}, merket ${dateTime(filing.validated_at)}` +
          (filing.elsewhere.withdrawn_at !== null
            ? `, angret ${dateTime(filing.elsewhere.withdrawn_at)}`
            : '')
        : `Kontrollert ${dateTime(filing.validated_at)}`,
    ];
    if (filing.submitted_at !== null) {
      parts.push(
        `sendt ${dateTime(filing.submitted_at)}` +
          (filing.submitted_by_name !== null ? ` av ${filing.submitted_by_name}` : ''),
      );
    }
    meta.textContent = parts.join(', ');
    item.append(meta);

    const paymentShown = filing.payment_kid !== null || filing.payment_due !== null;
    const owing = owes(filing.fastsatt_merverdiavgift);
    if (paymentShown) {
      const pay = document.createElement('p');
      pay.className = 'filing-meta';
      const bits: string[] = [];
      if (filing.payment_amount !== null) {
        bits.push(t(`Beløp ${kroner(filing.payment_amount)}`, `Amount ${kroner(filing.payment_amount)}`));
      }
      if (filing.payment_due !== null) {
        bits.push(t(`frist ${isoDate(filing.payment_due)}`, `due ${isoDate(filing.payment_due)}`));
      }
      if (filing.payment_account !== null) {
        bits.push(t(`til konto ${filing.payment_account}`, `to account ${filing.payment_account}`));
      }
      if (filing.payment_kid !== null) bits.push(`KID ${filing.payment_kid}`);
      pay.textContent =
        filing.paid_by !== null
          ? `${bits.join(', ')}.`
          : t(
              `${bits.join(', ')}. Betalingen føres som «Oppgjør av mva-melding til Skatteetaten».`,
              `${bits.join(', ')}. Record the payment as 'VAT return settlement with Skatteetaten'.`,
            );
      item.append(pay);
    }
    const unpaid = filing.unpaid;
    if (!marked && unpaid !== null && !isZeroAmount(unpaid) && unpaid !== filing.fastsatt_merverdiavgift) {
      const left = document.createElement('p');
      left.className = 'filing-meta';
      left.textContent =
        `Det som alt er betalt for terminen er trukket fra: ${unsigned(unpaid)} ` +
        `${owes(unpaid) ? 'gjenstår å betale' : 'skal tilbake til selskapet'}.`;
      item.append(left);
    }
    if (filing.paid_by !== null) {
      const paid = document.createElement('p');
      paid.className = 'filing-meta';
      paid.textContent =
        `${owing ? 'Betalt' : 'Tilbakebetalt'} ${isoDate(filing.paid_by.date)}, ` +
        `bilag ${filing.paid_by.voucher_no}.`;
      item.append(paid);
    }
    const problem = errorText(filing, 'meldingen');
    if (problem !== null) {
      const error = document.createElement('p');
      error.className = 'filing-meta';
      error.textContent = problem;
      item.append(error);
    }

    const links = document.createElement('div');
    links.className = 'filing-links';
    const mayRead = canInCompany(ctx.company, 'ledger:read');
    if (!marked && mayRead) {
      links.append(
        createDownloadButton(t('Meldingen (XML)', 'Return (XML)'), 'btn-link', (btn) => {
          if (!canInCompany(ctx.company, 'ledger:read')) return Promise.resolve();
          return downloadCompanyBlob({
            path: mvaFiledXmlPath(ctx.company.id, filing.id),
            filename: mvaXmlFilename(ctx.company, filing.year, filing.termin, filing.category),
            fallbackFilename: `mva-melding-${filing.year}-${filing.termin}.xml`,
            fallbackError: t(
              'Kunne ikke laste ned mva-meldingen (XML).',
              'Could not download the VAT return (XML).',
            ),
            trigger: btn,
            statusEl: ctx.statusEl ?? null,
          });
        }),
      );
    }
    if (mayRead) {
      for (const document_ of filing.documents) {
        if (document_.data_type === 'betalingsinformasjon' && paymentShown) continue;
        const label = DOCUMENT_TEXT[document_.data_type] ?? document_.filename;
        links.append(
          createDownloadButton(label, 'btn-link', (btn) => {
            if (!canInCompany(ctx.company, 'ledger:read')) return Promise.resolve();
            return downloadCompanyBlob({
              path: mvaDocumentPath(ctx.company.id, filing.id, document_.data_type),
              filename: document_.filename,
              fallbackFilename: `mva-${document_.data_type}-${filing.id}`,
              fallbackError: t(
                'Kunne ikke laste ned dokumentet fra mva-meldingen.',
                'Could not download the VAT return document.',
              ),
              trigger: btn,
              statusEl: ctx.statusEl ?? null,
            });
          }),
        );
      }
    }
    if (filing.status === 'sendt' && ctx.mayWrite && ctx.government.available) {
      const fetch = document.createElement('button');
      fetch.type = 'button';
      fetch.className = 'btn-link';
      fetch.textContent = 'Hent kvittering';
      fetch.addEventListener('click', () => ctx.onFetchReceipt(filing, fetch));
      links.append(fetch);
    }
    if (
      shouldOfferMvaPaymentLink({
        filedId: filing.id,
        unpaid,
        filedElsewhere: marked,
        mayWrite: ctx.mayWrite,
        yearClosed: current.year_closed === true,
        settlementAccountBalance: current.settlement_account_balance ?? ctx.settlementAccountBalance,
      }) &&
      unpaid !== null
    ) {
      const pay = document.createElement('a');
      pay.className = 'btn btn-primary btn-small';
      pay.href = `/kontantstrom/?mva=${filing.id}`;
      pay.textContent = owes(unpaid) ? 'Før betalingen' : 'Før tilbakebetalingen';
      links.append(pay);
    }
    if (
      ctx.mayManage &&
      ctx.psd2Readiness.ready &&
      (filing.status === 'sendt' || filing.status === 'mottatt') &&
      filing.paid_by === null &&
      filing.payment_amount !== null &&
      isPositiveAmount(filing.payment_amount) &&
      filing.payment_account !== null &&
      filing.payment_account.trim() !== '' &&
      filing.payment_kid !== null &&
      filing.payment_kid.trim() !== ''
    ) {
      const bankPay = document.createElement('button');
      bankPay.type = 'button';
      bankPay.className = 'btn btn-ghost btn-small';
      bankPay.textContent = 'Betal MVA i banken (PSD2)';
      bankPay.addEventListener('click', () => {
        openPsd2PayDialog(
          {
            kind: 'mva_filing',
            companyId: ctx.company.id,
            filingId: filing.id,
            periodLabel: current.label,
            amount: filing.payment_amount!,
            dueDate: filing.payment_due,
            account: filing.payment_account!,
            kid: filing.payment_kid!,
          },
          ctx.psd2Readiness,
        );
      });
      links.append(bankPay);
    }
    item.append(links);
    list.append(item);
  }
  show(el('#history'), current.filings.length > 0);
}

export function renderReconciliation(check: MvaReconciliationCheck | null): void {
  const card = el('#reconciliation-card');
  const badgeEl = el('#reconciliation-badge');
  const metaEl = el('#reconciliation-meta');
  const okEl = el('#reconciliation-ok');
  const listEl = el<HTMLUListElement>('#reconciliation-list');
  const errorEl = el('#reconciliation-error');
  if (check === null) {
    badgeEl.textContent = '';
    delete badgeEl.dataset.tone;
    metaEl.textContent = '';
    show(okEl, false);
    listEl.replaceChildren();
    show(listEl, false);
    errorEl.textContent = 'Kunne ikke laste avstemming og avvikskontroll akkurat nå.';
    show(errorEl, true);
    show(card, true);
    return;
  }
  show(errorEl, false);
  const summary = reconciliationSummary(check);
  badgeEl.textContent = summary;
  const hasWarnings = check.funn.some((item) => item.alvor === 'advarsel');
  if (check.funn.length === 0) badgeEl.dataset.tone = 'ok';
  else if (hasWarnings) badgeEl.dataset.tone = 'error';
  else delete badgeEl.dataset.tone;

  metaEl.textContent = reconciliationMeta(check, kroner);
  show(okEl, check.funn.length === 0);

  listEl.replaceChildren(
    ...check.funn.map((item) => {
      const li = document.createElement('li');
      li.className = 'reconciliation-item';
      li.dataset.severity = item.alvor;

      const head = document.createElement('div');
      head.className = 'reconciliation-item-head';
      head.append(
        mvaBadge(
          reconciliationSeverityLabel(item.alvor),
          item.alvor === 'advarsel' ? 'error' : undefined,
        ),
      );
      const title = document.createElement('span');
      title.className = 'reconciliation-item-title';
      title.textContent = item.tittel;
      head.append(title);

      const metaParts: string[] = [];
      if (item.belop !== null) metaParts.push(kroner(item.belop));
      if (item.referanse !== null && item.referanse !== '') metaParts.push(item.referanse);
      if (metaParts.length > 0) {
        const metaSpan = document.createElement('span');
        metaSpan.className = 'reconciliation-item-meta';
        metaSpan.textContent = metaParts.join(' · ');
        head.append(metaSpan);
      }

      const body = document.createElement('p');
      body.className = 'reconciliation-item-body';
      body.textContent = item.forklaring;
      li.append(head, body);

      const action = reconciliationActionLink(item);
      if (action !== null) {
        const link = document.createElement('a');
        link.className = 'reconciliation-item-link';
        link.href = action.href;
        link.textContent = `${action.label} →`;
        li.append(link);
      }
      return li;
    }),
  );
  show(listEl, check.funn.length > 0);
  show(card, true);
}
