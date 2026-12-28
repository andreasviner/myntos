/**
 * Open claims, credits and payments from Skatteetaten on `/meldinger/`.
 *
 * The answer can be incomplete (`status: 'ufullstendig'`): claims are shielded,
 * a source was down, or one of the lists could not be fetched. The page then
 * never says that nothing is owed, only what it knows.
 */

import type { BetalingItem, KravItem, KravOgBetalinger, TilgodeItem } from '../api';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import {
  formatAccountNumber,
  inferCashFlowTypeForKrav,
  isComplete,
  isPositiveAmount,
  kravStatusLabel,
  kravStatusTone,
  kravTotalAmount,
} from '../meldinger';
import {
  inferSkattekravPurposeCode,
  openPsd2PayDialog,
  type Psd2PaymentReadiness,
} from '../psd2_pay_flow';
import { textEl } from './dom';

export interface KravContext {
  companyId: number;
  psd2Readiness: Psd2PaymentReadiness;
  mayManage: boolean;
  mayWrite: boolean;
}

function kravRow(
  item: KravItem,
  today: string,
  { companyId, psd2Readiness, showPsd2, mayWrite }: KravContext & { showPsd2: boolean },
): HTMLTableRowElement {
  const tr = document.createElement('tr');

  const dueTd = document.createElement('td');
  dueTd.textContent = item.forfallsdato !== null ? isoDate(item.forfallsdato) : 'Ikke oppgitt';

  const whatTd = document.createElement('td');
  whatTd.append(item.beskrivelse);
  const details: string[] = [];
  if (item.periode !== null) details.push(`Periode ${item.periode}`);
  if (isPositiveAmount(item.renter_belop)) {
    details.push(`Renter ${kroner(item.renter_belop)}`);
  }
  if (isPositiveAmount(item.gebyr_belop)) {
    details.push(`Gebyr ${kroner(item.gebyr_belop)}`);
  }
  if (item.annen_part) {
    details.push(
      t(
        'Står på innehaveren eller en annen enn selskapet',
        'Registered on the owner or someone other than the company',
      ),
    );
  }
  if (details.length > 0) {
    whatTd.append(textEl('span', details.join(' · '), 'sub-line'));
  }

  const payTd = document.createElement('td');
  if (item.kid !== null) {
    payTd.append(textEl('span', `KID ${item.kid}`, 'mono'));
  }
  const acct = formatAccountNumber(item.kontonummer);
  if (acct !== '') {
    payTd.append(textEl('span', `Konto ${acct}`, 'sub-line mono'));
  }
  if (item.kid === null && acct === '') {
    payTd.textContent = 'Ikke oppgitt';
  }

  const totalAmt = kravTotalAmount(item);
  const amountTd = document.createElement('td');
  amountTd.className = 'num';
  amountTd.textContent = kroner(totalAmt);

  const statusTd = document.createElement('td');
  const badge = textEl('span', kravStatusLabel(item, today), 'badge');
  badge.dataset.tone = kravStatusTone(item, today);
  statusTd.append(badge);

  tr.append(dueTd, whatTd, payTd, amountTd, statusTd);
  if (showPsd2 || mayWrite) {
    const actionTd = document.createElement('td');
    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'krav-row-actions';
    if (isPositiveAmount(totalAmt)) {
      if (showPsd2 && item.kontonummer !== null && item.kontonummer.trim() !== '') {
        const payBtn = document.createElement('button');
        payBtn.type = 'button';
        payBtn.className = 'btn btn-ghost btn-small';
        payBtn.textContent = 'Betal krav i banken (PSD2)';
        payBtn.addEventListener('click', () => {
          openPsd2PayDialog(
            {
              kind: 'tax_claim',
              companyId,
              title: item.beskrivelse || item.kravtype || 'Skattekrav',
              amount: totalAmt,
              dueDate: item.forfallsdato,
              account: item.kontonummer!,
              kid: item.kid,
              purposeCode: inferSkattekravPurposeCode(item.kravtype, item.beskrivelse),
            },
            psd2Readiness,
          );
        });
        actionsWrap.append(payBtn);
      }
      if (mayWrite) {
        const cfParams = new URLSearchParams({
          type: inferCashFlowTypeForKrav(item),
          belop: totalAmt,
          tekst: item.kid
            ? `${item.beskrivelse || item.kravtype || 'Skattekrav'} (KID ${item.kid})`
            : item.beskrivelse || item.kravtype || 'Skattekrav',
          part: 'Skatteetaten',
        });
        if (item.forfallsdato !== null) cfParams.set('dato', item.forfallsdato);
        const recordLink = document.createElement('a');
        recordLink.className = 'btn btn-ghost btn-small';
        recordLink.href = `/kontantstrom/?${cfParams.toString()}`;
        recordLink.textContent = 'Før betaling';
        actionsWrap.append(recordLink);
      }
    }
    if (actionsWrap.childNodes.length > 0) actionTd.append(actionsWrap);
    tr.append(actionTd);
  }
  return tr;
}

function betalingRow(item: BetalingItem): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const dateTd = textEl('td', item.dato !== null ? isoDate(item.dato) : 'Ikke oppgitt');
  const typeTd = textEl('td', item.retning === 'utbetaling' ? 'Utbetaling' : 'Innbetaling');
  const descTd = textEl('td', item.beskrivelse);
  const kidTd = textEl('td', item.kid ?? '', 'mono');
  const amountTd = textEl('td', kroner(item.belop), 'num');
  tr.append(dateTd, typeTd, descTd, kidTd, amountTd);
  return tr;
}

function tilgodeRow(item: TilgodeItem): HTMLTableRowElement {
  const tr = document.createElement('tr');
  tr.append(
    textEl('td', item.beskrivelse),
    textEl('td', item.periode ?? ''),
    textEl('td', kroner(item.belop), 'num'),
  );
  return tr;
}

/** A sum from a list that is not complete is a floor, and nothing at all when it is zero. */
function sumText(amount: string, complete: boolean): string {
  if (complete) return kroner(amount);
  if (!isPositiveAmount(amount)) return t('Ukjent', 'Unknown');
  return t(`Minst ${kroner(amount)}`, `At least ${kroner(amount)}`);
}

export function renderKrav(data: KravOgBetalinger, context: KravContext): void {
  const kravStatus = el<HTMLParagraphElement>('#krav-status');
  el('#krav-pilot-note').textContent = data.pilot_merknad;
  const setupNotice = el('#krav-setup-notice');
  const setupText = el('#krav-setup-text');
  const setupLink = el('#krav-setup-link');
  const incompleteNotice = el('#krav-incomplete');
  const dataBox = el('#krav-data');

  if (!data.tilgjengelig) {
    show(dataBox, false);
    show(incompleteNotice, false);
    if (data.status === 'mangler_systembruker' || data.status === 'ingen_tilgang_pilot') {
      setupText.textContent = data.status_melding ?? '';
      show(setupNotice, true);
      show(setupLink, data.status === 'mangler_systembruker');
      clearStatus(kravStatus);
    } else {
      show(setupNotice, false);
      setStatus(
        kravStatus,
        data.status_melding ?? 'Krav og betalinger fra Skatteetaten er ikke tilgjengelig nå.',
      );
    }
    return;
  }

  show(setupNotice, false);
  clearStatus(kravStatus);
  incompleteNotice.textContent = data.status_melding ?? '';
  show(incompleteNotice, data.status === 'ufullstendig');
  show(dataBox, true);

  // «0 kr» og «ingen krav» sies bare når hele svaret er lest. Ellers vet vi det ikke.
  const kravComplete = isComplete(data, ['krav']);
  const paymentsComplete = isComplete(data, ['innbetalinger', 'utbetalinger']);

  el('#sum-utestaaende').textContent = sumText(data.sum_utestaaende, kravComplete);
  const forfaltNote = el('#sum-forfalt-note');
  if (isPositiveAmount(data.sum_forfalt)) {
    forfaltNote.textContent = `Herav ${kroner(data.sum_forfalt)} forfalt`;
    show(forfaltNote, true);
  } else {
    show(forfaltNote, false);
  }
  el('#sum-tilgode').textContent = sumText(data.sum_tilgode, kravComplete);
  el('#sum-innbetalinger').textContent = sumText(
    data.sum_innbetalinger,
    isComplete(data, ['innbetalinger']),
  );
  // Et netto av to ufullstendige summer kan slå begge veier, så det blir ikke engang «minst».
  el('#sum-netto').textContent = kravComplete ? kroner(data.netto_saldo) : t('Ukjent', 'Unknown');
  el('#krav-period-note').textContent = `${isoDate(data.fra_dato)} til ${isoDate(data.til_dato)}`;

  const today = todayIso();
  const showPsd2 = context.mayManage && context.psd2Readiness.ready;
  show(el('#krav-action-th'), showPsd2 || context.mayWrite);
  el('#krav-rows').replaceChildren(
    ...data.krav.map((item) => kravRow(item, today, { ...context, showPsd2 })),
  );
  show(el('#krav-empty'), data.krav.length === 0 && kravComplete);
  show(el('#krav-unknown'), data.krav.length === 0 && !kravComplete);

  el('#tilgode-rows').replaceChildren(...data.tilgode.map((item) => tilgodeRow(item)));
  show(el('#tilgode-card'), data.tilgode.length > 0);

  el('#betalinger-rows').replaceChildren(...data.betalinger.map((item) => betalingRow(item)));
  show(el('#betalinger-empty'), data.betalinger.length === 0 && paymentsComplete);
  show(el('#betalinger-unknown'), !paymentsComplete);
}
