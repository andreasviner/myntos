/**
 * The card on `/toll-og-mva/` that fetches Tolletaten's declaration overviews from Altinn.
 *
 * What it imports is only registered. Nothing is booked before the person has seen
 * what the VAT is calculated from.
 */

import {
  getAltinnCustomsStatus,
  pullCustomsFromAltinn,
  type AltinnCustomsPullPayload,
  type AltinnCustomsPullResponse,
  type CustomsMvaCode,
} from '../api_skatt_ekstra';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { safeExternalHttpsUrl } from '../links';
import {
  errorMessage,
  importRowBadge,
  importRowBasisCell,
  importRowDetail,
  type CustomsContext,
} from './shared';

let altinnReady = false;
let altinnPullBusy = false;

/** Offer the last years and select the one the page shows. */
export function populateAltinnYearSelect(activeYear: number): void {
  const select = el<HTMLSelectElement>('#toll-altinn-year');
  const currentYear = new Date().getFullYear();
  const maxYear = Math.min(2100, Math.max(currentYear, activeYear));
  const minYear = Math.max(2000, Math.min(currentYear - 6, activeYear));
  const options: HTMLOptionElement[] = [];
  for (let yr = maxYear; yr >= minYear; yr -= 1) {
    const opt = document.createElement('option');
    opt.value = String(yr);
    opt.textContent = String(yr);
    options.push(opt);
  }
  select.replaceChildren(...options);
  select.value = String(activeYear);
}

function applyAltinnStatus(
  context: CustomsContext,
  status: string,
  statusMessage: string,
  inboxUrl: string | null | undefined,
): void {
  const badge = el('#toll-altinn-badge');
  const notice = el('#toll-altinn-notice');
  const noticeText = el('#toll-altinn-notice-text');
  const setupLink = el<HTMLAnchorElement>('#toll-altinn-setup-link');
  const companyLink = el<HTMLAnchorElement>('#toll-altinn-company-link');
  const inboxLink = el<HTMLAnchorElement>('#toll-altinn-inbox-link');
  const form = el<HTMLFormElement>('#toll-altinn-form');
  const readonlyNote = el('#toll-altinn-readonly');
  const previewBtn = el<HTMLButtonElement>('#toll-altinn-preview');
  const importBtn = el<HTMLButtonElement>('#toll-altinn-import');

  const safeInbox = safeExternalHttpsUrl(inboxUrl);
  if (safeInbox !== null) {
    inboxLink.href = safeInbox;
  }

  const isReady = status === 'klar';
  altinnReady = isReady;

  if (isReady) {
    badge.className = 'badge badge-ok';
    badge.textContent = 'Klar';
  } else if (status === 'mangler_systembruker' || status === 'mangler_ressurs') {
    badge.className = 'badge badge-warn';
    badge.textContent = 'Mangler tilkobling';
  } else if (status === 'mangler_orgnr') {
    badge.className = 'badge badge-warn';
    badge.textContent = 'Mangler org.nr.';
  } else {
    badge.className = 'badge';
    badge.textContent = 'Ikke konfigurert';
  }
  show(badge, true);

  const writable = context.mayWrite();
  if (isReady) {
    show(notice, false);
    show(form, writable);
    show(readonlyNote, !writable);
    previewBtn.disabled = !writable;
    importBtn.disabled = !writable;
  } else {
    noticeText.textContent = statusMessage;
    show(notice, true);
    show(setupLink, status === 'mangler_systembruker' || status === 'mangler_ressurs');
    show(companyLink, status === 'mangler_orgnr');
    show(
      inboxLink,
      safeInbox !== null &&
        (status === 'ikke_konfigurert' ||
          status === 'mangler_systembruker' ||
          status === 'mangler_ressurs'),
    );
    show(form, false);
    show(readonlyNote, false);
    previewBtn.disabled = true;
    importBtn.disabled = true;
  }
}

export async function loadAltinnStatus(context: CustomsContext): Promise<void> {
  const statusNode = el('#toll-altinn-status');
  setStatus(statusNode, '');
  try {
    const st = await getAltinnCustomsStatus(context.company().id);
    applyAltinnStatus(context, st.status, st.status_message, st.altinn_inbox_url);
  } catch (err) {
    altinnReady = false;
    show(el('#toll-altinn-form'), false);
    el<HTMLButtonElement>('#toll-altinn-preview').disabled = true;
    el<HTMLButtonElement>('#toll-altinn-import').disabled = true;
    setStatus(statusNode, errorMessage(err, 'Kunne ikke sjekke Altinn-status for Tolletaten.'));
  }
}

function renderAltinnPullResult(context: CustomsContext, res: AltinnCustomsPullResponse): void {
  const statusNode = el('#toll-altinn-status');
  const resultBox = el('#toll-altinn-result');

  if (!res.available) {
    applyAltinnStatus(context, res.status, res.status_message, res.altinn_inbox_url);
    setStatus(statusNode, '');
    resultBox.replaceChildren();
    show(resultBox, false);
    return;
  }

  setStatus(statusNode, res.status_message, res.error_count === 0 ? 'ok' : 'error');

  const safeInbox = safeExternalHttpsUrl(res.altinn_inbox_url);
  const fragments: HTMLElement[] = [];

  const meta = document.createElement('p');
  meta.className = 'altinn-meta';
  meta.textContent = `Tidsrom: ${isoDate(res.from_date)} til ${isoDate(res.to_date)} (${res.correspondences_checked} av ${res.correspondences_found} meldinger kontrollert)`;
  fragments.push(meta);

  if (res.correspondences.length > 0) {
    const head = document.createElement('div');
    head.className = 'altinn-result-head';
    const title = document.createElement('h3');
    title.className = 'sub-title';
    title.textContent = 'Kontrollerte meldinger fra Altinn';
    head.append(title);
    if (safeInbox !== null) {
      const link = document.createElement('a');
      link.className = 'altinn-inline-link';
      link.href = safeInbox;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = 'Åpne innboks i Altinn ↗';
      head.append(link);
    }
    fragments.push(head);

    const list = document.createElement('ul');
    list.className = 'altinn-corr-list';
    for (const corr of res.correspondences) {
      const li = document.createElement('li');
      li.className = 'altinn-corr-item';

      const top = document.createElement('div');
      top.className = 'altinn-corr-top';
      const pub = document.createElement('span');
      pub.className = 'altinn-corr-date';
      pub.textContent = corr.published_at ? isoDate(corr.published_at) : '–';
      const corrTitle = document.createElement('strong');
      corrTitle.className = 'altinn-corr-title';
      if (corr.title) {
        corrTitle.dataset.noTranslate = 'true';
        corrTitle.textContent = corr.title;
      } else {
        corrTitle.textContent = 'Deklarasjonsoversikt';
      }
      top.append(pub, corrTitle);
      li.append(top);

      if (corr.attachment_names.length > 0) {
        const attLine = document.createElement('p');
        attLine.className = 'altinn-corr-attachments';
        const attLabel = document.createElement('span');
        attLabel.textContent = 'Vedlegg:';
        const attVal = document.createElement('span');
        attVal.dataset.noTranslate = 'true';
        attVal.textContent = corr.attachment_names.join(', ');
        attLine.append(attLabel, document.createTextNode(' '), attVal);
        li.append(attLine);
      }

      if (corr.note) {
        const noteEl = document.createElement('p');
        noteEl.className = 'altinn-corr-note';
        noteEl.textContent = corr.note;
        li.append(noteEl);
        if (safeInbox !== null && corr.note.toLowerCase().includes('pdf')) {
          const pdfLink = document.createElement('a');
          pdfLink.className = 'altinn-inline-link';
          pdfLink.href = safeInbox;
          pdfLink.target = '_blank';
          pdfLink.rel = 'noopener noreferrer';
          pdfLink.textContent = 'Åpne i Altinn ↗';
          li.append(pdfLink);
        }
      }

      list.append(li);
    }
    fragments.push(list);
  }

  if (res.rows.length > 0) {
    const rowsTitle = document.createElement('h3');
    rowsTitle.className = 'sub-title';
    rowsTitle.textContent = res.dry_run
      ? 'Forhåndsvisning av deklarasjoner'
      : 'Resultat per deklarasjon';
    fragments.push(rowsTitle);

    const scroll = document.createElement('div');
    scroll.className = 'table-scroll';
    const table = document.createElement('table');
    table.className = 'data';

    const thead = document.createElement('thead');
    const headRow = document.createElement('tr');
    const headers: Array<[string, boolean]> = [
      ['Deklarasjon', false],
      ['Mva-kode', false],
      ['Mva-grunnlag', true],
      ['Innførselsmva', true],
      ['Status', false],
    ];
    for (const [label, isNum] of headers) {
      const th = document.createElement('th');
      if (isNum) th.className = 'num';
      th.textContent = label;
      headRow.append(th);
    }
    thead.append(headRow);

    const tbody = document.createElement('tbody');
    for (const row of res.rows) {
      const tr = document.createElement('tr');

      const declTd = document.createElement('td');
      if (row.declaration_number) {
        declTd.dataset.noTranslate = 'true';
        declTd.textContent = row.declaration_number;
      } else {
        declTd.textContent = '(mangler nr)';
      }

      const codeTd = document.createElement('td');
      codeTd.textContent = row.mva_code ?? '–';

      const basisTd = importRowBasisCell(row);

      const vatTd = document.createElement('td');
      vatTd.className = 'num';
      vatTd.textContent =
        row.vat_amount_nok !== null && row.vat_basis_nok !== null
          ? kroner(row.vat_amount_nok)
          : '–';

      const statusTd = document.createElement('td');
      const statusWrap = document.createElement('div');
      statusWrap.className = 'row-status-cell';
      statusWrap.append(importRowBadge(row));
      const detail = importRowDetail(row);
      if (detail !== null) statusWrap.append(detail);
      statusTd.append(statusWrap);

      tr.append(declTd, codeTd, basisTd, vatTd, statusTd);
      tbody.append(tr);
    }

    table.append(thead, tbody);
    scroll.append(table);
    fragments.push(scroll);
  }

  resultBox.replaceChildren(...fragments);
  show(resultBox, fragments.length > 0);
}

async function runAltinnPull(
  context: CustomsContext,
  dryRun: boolean,
  reload: () => Promise<void>,
): Promise<void> {
  if (!altinnReady || !context.mayWrite() || altinnPullBusy) return;
  const statusNode = el('#toll-altinn-status');
  const previewBtn = el<HTMLButtonElement>('#toll-altinn-preview');
  const importBtn = el<HTMLButtonElement>('#toll-altinn-import');
  setStatus(statusNode, '');

  const yearVal = Number(el<HTMLSelectElement>('#toll-altinn-year').value);
  const code = el<HTMLSelectElement>('#toll-altinn-code').value as CustomsMvaCode;
  const fromVal = el<HTMLInputElement>('#toll-altinn-from').value.trim();
  const toVal = el<HTMLInputElement>('#toll-altinn-to').value.trim();

  if (fromVal && toVal && fromVal > toVal) {
    setStatus(statusNode, 'Fra-dato kan ikke være etter til-dato.');
    return;
  }

  const payload: AltinnCustomsPullPayload = {
    year: Number.isInteger(yearVal) ? yearVal : context.year(),
    from_date: fromVal || null,
    to_date: toVal || null,
    default_mva_code: code,
    dry_run: dryRun,
  };

  altinnPullBusy = true;
  previewBtn.disabled = true;
  importBtn.disabled = true;
  if (dryRun) {
    previewBtn.textContent = 'Henter fra Altinn …';
  } else {
    importBtn.textContent = 'Importerer fra Altinn …';
  }

  let shouldReload = false;
  try {
    const res = await pullCustomsFromAltinn(context.company().id, payload);
    renderAltinnPullResult(context, res);
    shouldReload = !dryRun && res.imported_count > 0;
  } catch (err) {
    setStatus(statusNode, errorMessage(err, 'Kunne ikke hente tolldeklarasjoner fra Altinn.'));
  } finally {
    altinnPullBusy = false;
    previewBtn.textContent = 'Forhåndsvis fra Altinn';
    importBtn.textContent = 'Hent og importer fra Altinn';
    const canRun = altinnReady && context.mayWrite();
    previewBtn.disabled = !canRun;
    importBtn.disabled = !canRun;
  }

  // Reloading the declarations table is separate from the pull itself so a
  // table-refresh error never overwrites a successful import confirmation.
  if (shouldReload) {
    await reload();
  }
}

/** Wire up the card. `reload` refreshes the declaration table after an import. */
export function initAltinnPull(context: CustomsContext, reload: () => Promise<void>): void {
  el('#toll-altinn-preview').addEventListener(
    'click',
    () => void runAltinnPull(context, true, reload),
  );
  el<HTMLFormElement>('#toll-altinn-form').addEventListener('submit', (event) => {
    event.preventDefault();
    void runAltinnPull(context, false, reload);
  });
}
