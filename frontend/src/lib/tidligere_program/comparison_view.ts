/**
 * Parallel-run comparison result renderer for `/tidligere-program/`.
 */

import type { SaftComparisonReview, SaftImport } from '../api';
import { isoDate, kroner } from '../format';
import { isWorking } from '../saftimport';

const MONTHS = [
  'jan', 'feb', 'mar', 'apr', 'mai', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'des',
];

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

function compareTable(headings: string[], rows: string[][], numeric: number[]): HTMLDivElement {
  const wrap = node('div', undefined, 'table-scroll');
  const table = node('table');
  const head = node('tr');
  headings.forEach((text, index) =>
    head.append(node('th', text, numeric.includes(index) ? 'num' : undefined)),
  );
  const thead = node('thead');
  thead.append(head);
  const body = node('tbody');
  for (const values of rows) {
    const row = node('tr');
    values.forEach((text, index) =>
      row.append(node('td', text, numeric.includes(index) ? 'num' : undefined)),
    );
    body.append(row);
  }
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function renderComparisonResult(compareBody: HTMLDivElement, result: SaftComparisonReview): void {
  const span = `fra ${isoDate(result.start_date)} til ${isoDate(result.through)}`;
  const verdict = node(
    'p',
    result.matches
      ? `Alt stemmer ${span}: ${result.accounts_compared} kontoer, ${result.parties_compared} ` +
          `kunder og leverandører og mva for ${result.terms_compared} terminer er likt i begge programmene.`
      : `De to programmene skiller lag ${span}: ${result.accounts.length} kontoer, ` +
          `${result.parties.length} kunder og leverandører og ${result.vat.length} mva-linjer er ulike.`,
    'status',
  );
  verdict.dataset.tone = result.matches ? 'ok' : 'error';
  compareBody.append(verdict);
  if (result.accounts.length > 0) {
    compareBody.append(node('h3', 'Kontoer'));
    compareBody.append(
      compareTable(
        ['Konto', 'I filen', 'I Myntos', 'Forskjell', 'Måneder'],
        result.accounts.map((row) => [
          `${row.account_number} ${row.description}`,
          kroner(row.in_file),
          kroner(row.in_myntos),
          kroner(row.difference),
          row.months.map((m) => MONTHS[m - 1]).join(' '),
        ]),
        [1, 2, 3],
      ),
    );
  }
  if (result.parties.length > 0) {
    compareBody.append(node('h3', 'Kunder og leverandører'));
    compareBody.append(
      compareTable(
        ['Navn', 'I filen', 'I Myntos', 'Forskjell'],
        result.parties.map((row) => [
          `${row.name}${row.party_id === null ? ' (ikke i Myntos)' : ''}`,
          kroner(row.in_file),
          kroner(row.in_myntos),
          kroner(row.difference),
        ]),
        [1, 2, 3],
      ),
    );
  }
  if (result.vat.length > 0) {
    compareBody.append(node('h3', 'Mva per termin'));
    compareBody.append(
      compareTable(
        ['Termin', 'Kode', 'Grunnlag i filen', 'Grunnlag i Myntos', 'Mva i filen', 'Mva i Myntos'],
        result.vat.map((row) => [
          row.termin,
          row.spesifikasjon === null ? row.code : `${row.code} (${row.spesifikasjon})`,
          kroner(row.base_in_file),
          kroner(row.base_in_myntos),
          kroner(row.vat_in_file),
          kroner(row.vat_in_myntos),
        ]),
        [2, 3, 4, 5],
      ),
    );
  }
  if (result.findings.length > 0) {
    const details = node('details', undefined, 'notes');
    details.append(node('summary', 'Hva som ble sammenlignet'));
    const list = node('ul', undefined, 'findings');
    list.append(...result.findings.map((f) => node('li', f.message)));
    details.append(list);
    compareBody.append(details);
  }
}

export function renderComparisonView(compareBody: HTMLDivElement, job: SaftImport | null): void {
  compareBody.replaceChildren();
  if (job === null) return;
  if (isWorking(job)) {
    compareBody.append(node('p', job.step ?? 'Sammenligner …', 'card-hint'));
    return;
  }
  if (job.status === 'failed') {
    const status = node('p', job.error ?? 'Filen kunne ikke leses.', 'status');
    status.dataset.tone = 'error';
    compareBody.append(status);
    return;
  }
  const result = job.review;
  if (result === null || result.kind !== 'sammenligning') return;
  renderComparisonResult(compareBody, result);
}
