/**
 * Post-import VAT-period confirmation checklist for `/tidligere-program/`.
 *
 * Asks which VAT terms in the imported years were already filed from the
 * previous program so Myntos marks them «Sendt fra et annet program» instead of
 * showing them as overdue.
 */

import {
  ApiError,
  getMvaOverview,
  markMvaFiledElsewhere,
  type Company,
  type MvaPeriodRow,
} from '../api';
import { setStatus } from '../dom';
import { kroner, todayIso } from '../format';
import { defaultFiledOn, termsToConfirm } from '../saftimport';
import { canInCompany } from '../session';

/** En termin å spørre om, med meldingen den hører til for et selskap med to. */
interface TermQuestion {
  row: MvaPeriodRow;
  naering: string | null;
  naeringLabel: string | null;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined) made.className = className;
  return made;
}

export async function renderVatTerms(
  company: Company,
  box: HTMLDivElement,
  years: number[],
): Promise<void> {
  box.replaceChildren();
  if (!canInCompany(company, 'ledger:write')) return;
  const questions: TermQuestion[] = [];
  try {
    for (const year of years) {
      const main = await getMvaOverview(company.id, year);
      if (!main.vat_registered) return;
      const meldinger = [main];
      for (const other of main.naeringer.filter((n) => !n.is_main)) {
        meldinger.push(await getMvaOverview(company.id, year, other.category));
      }
      const two = main.naeringer.length > 1;
      for (const overview of meldinger) {
        const label = main.naeringer.find((n) => n.category === overview.naering)?.label ?? null;
        for (const row of termsToConfirm(overview.periods)) {
          questions.push({
            row,
            naering: two ? overview.naering : null,
            naeringLabel: two ? label : null,
          });
        }
      }
    }
  } catch {
    // Spørsmålet er en snarvei; Mva-siden spør om det samme termin for termin.
    return;
  }
  if (questions.length === 0) return;

  box.append(node('h3', 'Mva-meldingene det gamle programmet leverte'));
  box.append(
    node(
      'p',
      'Kryss av terminene som ble levert fra det gamle programmet. Da står de ikke som ' +
        'forsinket, og Myntos sender ikke en ny melding for dem: en ny melding for en termin ' +
        'erstatter den forrige hos Skatteetaten. Terminene der filene har det gamle ' +
        'programmets mva-oppgjør er krysset av.',
      'card-hint',
    ),
  );
  const list = node('ul', undefined, 'term-list');
  const boxes: { box: HTMLInputElement; question: TermQuestion }[] = [];
  for (const question of questions) {
    const { row } = question;
    const item = node('li');
    const label = node('label');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = row.elsewhere_proposal !== null;
    const amount = row.fastsatt_merverdiavgift;
    const proposal = row.elsewhere_proposal;
    const what =
      `${kroner(amount.replace(/^-/, ''))} ${amount.startsWith('-') ? 'til gode' : 'å betale'} etter Myntos · ` +
      (proposal === null
        ? 'ikke noe mva-oppgjør i filene'
        : `mva-oppgjør i filene, bilag ${proposal.voucher_no}` +
          (proposal.matches ? '' : `, som sier ${kroner(proposal.amount)}`));
    label.append(
      check,
      node('span', question.naeringLabel === null ? row.label : `${row.label}, ${question.naeringLabel}`),
      node('span', what, 'muted'),
    );
    item.append(label);
    list.append(item);
    boxes.push({ box: check, question });
  }
  box.append(list);
  const button = node('button', 'Merk som levert fra det gamle programmet', 'btn btn-primary');
  button.type = 'button';
  const status = node('p', undefined, 'status');
  status.hidden = true;
  box.append(button, status);

  button.addEventListener('click', () => {
    const chosen = boxes.filter((b) => b.box.checked).map((b) => b.question);
    if (chosen.length === 0) {
      setStatus(status, 'Kryss av minst en termin.');
      return;
    }
    button.disabled = true;
    void (async () => {
      const today = todayIso();
      let marked = 0;
      try {
        for (const { row, naering } of chosen) {
          button.textContent = `Merker ${marked + 1} av ${chosen.length} …`;
          const proposal = row.elsewhere_proposal;
          await markMvaFiledElsewhere(company.id, {
            aar: row.year,
            termin: row.termin,
            naering,
            filed_on: defaultFiledOn(row, today),
            amount: proposal?.amount ?? null,
            voucher_id: proposal?.voucher_id ?? null,
          });
          marked += 1;
        }
      } catch (error: unknown) {
        button.disabled = false;
        button.textContent = 'Merk som levert fra det gamle programmet';
        setStatus(
          status,
          (marked > 0 ? `${marked} av ${chosen.length} er merket. ` : '') +
            (error instanceof ApiError ? error.message : 'Vi fikk ikke merket terminene.'),
        );
        return;
      }
      await renderVatTerms(company, box, years);
      const done = node(
        'p',
        `${marked} ${marked === 1 ? 'termin er merket' : 'terminer er merket'} som sendt fra et ` +
          'annet program. Du ser dem under Mva-melding, der merkingen også kan angres.',
        'status',
      );
      done.dataset.tone = 'ok';
      box.append(done);
    })();
  });
}
