/**
 * DOM renderers for the advanced tax schedules on `/konsern/`
 * (SkatteFUNN, konsernbidrag, rentebegrensning, and DA/ANS deltakerfastsetting).
 *
 * All DOM construction uses `createElement` + `textContent` (zero `innerHTML`).
 */

import { el, show } from './dom';
import { formatDecimalInput, kroner } from './format';
import { formatPercent } from './spesial';

function buildTableHead(
  columns: readonly (readonly [string, boolean])[],
): HTMLTableSectionElement {
  const thead = document.createElement('thead');
  const tr = document.createElement('tr');
  for (const [label, isNum] of columns) {
    const th = document.createElement('th');
    if (isNum) th.className = 'num';
    th.textContent = label;
    tr.append(th);
  }
  thead.append(tr);
  return thead;
}

export function renderSkattefunnResult(result: Record<string, unknown>): void {
  const box = el('#sf-output');
  box.replaceChildren();
  const h = document.createElement('h3');
  h.textContent = `Beregnet SkatteFUNN-fradrag: ${kroner(String(result.tax_credit_nok ?? '0'))}`;
  const ul = document.createElement('ul');
  ul.className = 'summary-list';
  const items = [
    `Godkjente interne FoU-kostnader: ${kroner(String(result.eligible_internal_nok ?? '0'))}`,
    `Innkjøpt FoU: ${kroner(String(result.external_rd_costs_nok ?? '0'))}`,
    `Andre direkte kostnader: ${kroner(String(result.other_direct_costs_nok ?? '0'))}`,
    `Avkortet fradragsgrunnlag (maks 25 MNOK): ${kroner(String(result.capped_basis_nok ?? '0'))}`,
  ];
  for (const line of items) {
    const li = document.createElement('li');
    li.textContent = line;
    ul.appendChild(li);
  }
  box.append(h, ul);
  const warnings = Array.isArray(result.warnings) ? (result.warnings as string[]) : [];
  if (warnings.length > 0) {
    const wul = document.createElement('ul');
    wul.className = 'warn-list';
    for (const w of warnings) {
      const li = document.createElement('li');
      li.textContent = w;
      wul.appendChild(li);
    }
    box.appendChild(wul);
  }
  show(box, true);
}

export function renderKonsernbidragResult(result: Record<string, unknown>): void {
  const box = el('#kb-output');
  box.replaceChildren();
  const h = document.createElement('h3');
  h.textContent = `Skatteeffekt (22 %): ${kroner(String(result.tax_effect_nok ?? '0'))} | Netto egenkapitaleffekt: ${kroner(String(result.net_equity_impact_nok ?? '0'))}`;
  const tbl = document.createElement('table');
  tbl.className = 'data';
  const thead = buildTableHead([
    ['Konto', false],
    ['Tekst', false],
    ['Debet', true],
    ['Kredit', true],
  ]);
  const tbody = document.createElement('tbody');
  const lines = Array.isArray(result.voucher_lines)
    ? (result.voucher_lines as Record<string, string>[])
    : [];
  for (const ln of lines) {
    const tr = document.createElement('tr');
    const td1 = document.createElement('td');
    td1.textContent = ln.account_number ?? '';
    const td2 = document.createElement('td');
    td2.textContent = ln.account_name ?? '';
    const td3 = document.createElement('td');
    td3.className = 'num';
    td3.textContent = kroner(ln.debit ?? '0');
    const td4 = document.createElement('td');
    td4.className = 'num';
    td4.textContent = kroner(ln.credit ?? '0');
    tr.append(td1, td2, td3, td4);
    tbody.appendChild(tr);
  }
  tbl.append(thead, tbody);
  box.append(h, tbl);
  show(box, true);
}

export function renderRenteResult(result: Record<string, unknown>): void {
  const box = el('#rb-output');
  box.replaceChildren();
  const h = document.createElement('h3');
  h.textContent = `Avskåret rentefradrag: ${kroner(String(result.disallowed_interest_nok ?? '0'))} | Fradragsberettiget: ${kroner(String(result.deductible_interest_nok ?? '0'))}`;
  const ul = document.createElement('ul');
  ul.className = 'summary-list';
  const lines = [
    `Terskelbeløp: ${kroner(String(result.threshold_nok ?? '0'))}`,
    `25 % av skattemessig EBITDA: ${kroner(String(result.ebitda_cap_nok ?? '0'))}`,
    `Egenkapitalunntak oppfylt: ${result.equity_escape_applies === true ? 'Ja' : 'Nei'}`,
    `Fremføringsrett ved avskjæring: ${String(result.carryforward_years ?? 10)} år`,
  ];
  for (const txt of lines) {
    const li = document.createElement('li');
    li.textContent = txt;
    ul.appendChild(li);
  }
  box.append(h, ul);
  const notes = Array.isArray(result.notes) ? (result.notes as string[]) : [];
  for (const n of notes) {
    const p = document.createElement('p');
    p.textContent = n;
    box.appendChild(p);
  }
  show(box, true);
}

export function renderDeltakerResult(result: Record<string, unknown>): void {
  const box = el('#dk-output');
  box.replaceChildren();
  const h = document.createElement('h3');
  h.textContent = `Samlet estimert deltaker-skatt: ${kroner(String(result.total_estimated_tax_nok ?? '0'))}`;
  const tbl = document.createElement('table');
  tbl.className = 'data';
  const thead = buildTableHead([
    ['Deltaker', false],
    ['Eierandel', true],
    ['Resultatandel', true],
    ['Formuesandel', true],
    ['Uttak', true],
    ['Estimert skatt', true],
  ]);
  const tbody = document.createElement('tbody');
  const rows = Array.isArray(result.partners)
    ? (result.partners as Record<string, string>[])
    : [];
  for (const p of rows) {
    const tr = document.createElement('tr');
    const cells = [
      p.name ?? '',
      formatPercent(p.ownership_percent ?? '0'),
      kroner(p.share_of_result_nok ?? '0'),
      kroner(p.share_of_wealth_nok ?? '0'),
      kroner(p.withdrawals_nok ?? '0'),
      kroner(p.total_estimated_tax_nok ?? '0'),
    ];
    cells.forEach((val, i) => {
      const td = document.createElement('td');
      if (i === 0) td.setAttribute('data-no-translate', '');
      if (i > 0) td.className = 'num';
      td.textContent = val;
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
  tbl.append(thead, tbody);
  box.append(h, tbl);
  show(box, true);
}

export function addPartnerRow(initial?: Record<string, string>): void {
  const container = el('#dk-partners-list');
  const row = document.createElement('div');
  row.className = 'partner-row';
  const mkField = (label: string, cls: string, val: string) => {
    const lbl = document.createElement('label');
    lbl.className = 'field';
    const sp = document.createElement('span');
    sp.textContent = label;
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.className = cls;
    inp.value = val;
    lbl.append(sp, inp);
    return lbl;
  };
  row.append(
    mkField('Navn', 'dk-p-name', initial?.name ?? ''),
    mkField('Eierandel %', 'dk-p-pct', formatDecimalInput(initial?.ownership_percent ?? '50')),
    mkField('Uttak (NOK)', 'dk-p-withdrawals', initial?.withdrawals_nok ?? '0'),
    mkField('Skjermingsgrunnlag', 'dk-p-shield', initial?.shielding_basis_nok ?? '0'),
  );
  const rm = document.createElement('button');
  rm.type = 'button';
  rm.className = 'btn btn-ghost btn-small';
  rm.textContent = 'Fjern';
  rm.addEventListener('click', () => row.remove());
  row.appendChild(rm);
  container.appendChild(row);
}
