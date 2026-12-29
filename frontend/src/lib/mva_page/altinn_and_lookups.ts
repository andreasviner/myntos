/**
 * Maskinporten MVA lookups, Altinn VAT sync, and Altinn XML import controllers
 * for `/mva/`, extracted from `mva.astro` to keep the page module modular.
 */

import {
  ApiError,
  getMvaRegisterStatus,
  getMvaSubmissionStatus,
  type MvaRegisterStatus,
  type MvaSubmissionStatus,
} from '../api';
import {
  importMvaXml,
  syncMvaFromAltinn,
  type MvaAltinnSyncAction,
  type MvaAltinnSyncResult,
  type MvaXmlImportResult,
} from '../api_mva_import';
import { createRequestSequence, refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show, tableCell as cell } from '../dom';
export { cell };
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import { isZeroAmount } from '../mva';

/** Matches backend `MAX_MVA_XML_BYTES` (10 MiB). */
const MAX_MVA_XML_BYTES = 10 * 1024 * 1024;

export interface MvaSecondaryContext {
  companyId: number;
  year: number;
  naering: string | null;
  yearClosed: boolean;
  mayWrite: boolean;
}

export interface MvaAltinnImportController {
  resetForYearChange(): void;
}

export interface MvaLookupsController {
  resetForYearChange(): void;
}

function badge(text: string, tone?: string): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = 'badge';
  span.textContent = text;
  if (tone !== undefined) span.dataset.tone = tone;
  return span;
}

export function unsigned(amount: string): string {
  return kroner(amount.trim().replace(/^-/, ''));
}

export function owes(amount: string): boolean {
  return isZeroAmount(amount) || !amount.trim().startsWith('-');
}

function signedAmountLabel(amount: string): string {
  if (isZeroAmount(amount)) return kroner('0');
  const dir = owes(amount)
    ? t('å betale', 'payable')
    : t('til gode', 'refundable');
  return `${unsigned(amount)} ${dir}`;
}

function lookupStatusLabel(status: string): string {
  switch (status) {
    case 'levert':
      return t('Levert', 'Submitted');
    case 'ikke_levert':
      return t('Ikke levert', 'Not submitted');
    case 'forfalt':
      return t('Forfalt', 'Overdue');
    case 'fritatt':
      return t('Fritatt', 'Exempt');
    default:
      return status;
  }
}

function syncSourceLabel(source: string): string {
  switch (source) {
    case 'skatteetaten_status':
      return t('Skatteetaten (innsendingsstatus)', 'Skatteetaten (filing status)');
    case 'skatteetaten_melding':
      return t('Skatteetaten (mva-melding)', 'Skatteetaten (VAT return)');
    case 'altinn_dialogporten':
      return 'Altinn Dialogporten';
    default:
      return source;
  }
}

function syncActionInfo(action: MvaAltinnSyncAction): { label: string; tone?: string } {
  switch (action) {
    case 'allerede_i_myntos':
      return { label: t('Allerede lukket i Myntos', 'Already closed in Myntos'), tone: 'ok' };
    case 'klar_for_merking':
      return { label: t('Klar for merking', 'Ready to mark') };
    case 'ikke_levert':
      return { label: t('Ikke levert i Altinn', 'Not submitted in Altinn') };
    case 'ikke_utlopt':
      return { label: t('Ikke utløpt', 'Not ended') };
  }
}

/** Wires the Maskinporten register-status and submission-status lookup buttons. */
export function mountSkatteetatenLookups(
  getContext: () => MvaSecondaryContext,
): MvaLookupsController {
  const regSeq = createRequestSequence();
  const subSeq = createRequestSequence();
  function renderRegisterStatus(res: MvaRegisterStatus): void {
    const box = el('#registerstatus-result');
    const sourceText =
      res.kilde === 'skatteetaten'
        ? t(
            'Hentet fra Skatteetaten (Merverdiavgiftsregisteret)',
            'Fetched from Skatteetaten (VAT Register)',
          )
        : t(
            'Lokal registreringsstatus (Maskinporten ikke konfigurert eller utilgjengelig)',
            'Local registration status (Maskinporten not configured or unavailable)',
          );
    const parts: string[] = [
      res.registered
        ? t('Registrert i Merverdiavgiftsregisteret', 'Registered in the VAT Register')
        : t('Ikke registrert i Merverdiavgiftsregisteret', 'Not registered in the VAT Register'),
    ];
    if (res.registration_date) {
      parts.push(t(`registrert ${isoDate(res.registration_date)}`, `registered ${isoDate(res.registration_date)}`));
    }
    if (res.deregistration_date) {
      parts.push(t(`slettet ${isoDate(res.deregistration_date)}`, `deregistered ${isoDate(res.deregistration_date)}`));
    }
    if (res.category) {
      parts.push(t(`kategori: ${res.category}`, `category: ${res.category}`));
    }
    if (res.period_type) {
      parts.push(t(`termin: ${res.period_type}`, `period: ${res.period_type}`));
    }

    const heading = document.createElement('p');
    const strong = document.createElement('strong');
    strong.textContent = parts.join(' · ');
    heading.append(strong);
    const meta = document.createElement('p');
    meta.className = 'card-hint';
    meta.textContent = res.melding ? `${sourceText}. ${res.melding}` : sourceText;
    box.replaceChildren(heading, meta);
    show(box, true);
  }

  function renderSubmissionStatus(res: MvaSubmissionStatus): void {
    const box = el('#innsendingsstatus-result');
    const sourceText =
      res.kilde === 'skatteetaten'
        ? t(
            `Innsendingsstatus for ${res.year} fra Skatteetaten`,
            `Filing status for ${res.year} from Skatteetaten`,
          )
        : t(
            `Lokal innsendingsstatus for ${res.year} fra Myntos`,
            `Local filing status for ${res.year} from Myntos`,
          );
    const meta = document.createElement('p');
    meta.className = 'card-hint';
    meta.textContent = res.melding ? `${sourceText}. ${res.melding}` : sourceText;

    if (res.terms.length === 0) {
      const empty = document.createElement('p');
      empty.textContent = t(
        `Ingen terminer funnet for ${res.year}.`,
        `No VAT periods found for ${res.year}.`,
      );
      box.replaceChildren(meta, empty);
      show(box, true);
      return;
    }

    const wrap = document.createElement('div');
    wrap.className = 'table-scroll';
    const table = document.createElement('table');
    table.className = 'data';
    const thead = document.createElement('thead');
    const headRow = document.createElement('tr');
    const labels = [
      t('Termin', 'Period'),
      t('Frist', 'Deadline'),
      t('Status', 'Status'),
      t('Referanse', 'Reference'),
    ];
    for (const label of labels) {
      const th = document.createElement('th');
      th.textContent = label;
      headRow.append(th);
    }
    thead.append(headRow);
    const tbody = document.createElement('tbody');
    for (const term of res.terms) {
      const tr = document.createElement('tr');
      const termLabel =
        term.period_name ??
        (term.termin !== null
          ? t(`${term.termin}. termin`, `Period ${term.termin}`)
          : String(term.year));
      const statusCell = document.createElement('td');
      const tone =
        term.status === 'levert' ? 'ok' : term.status === 'forfalt' ? 'error' : undefined;
      statusCell.append(badge(lookupStatusLabel(term.status), tone));
      tr.append(
        cell(termLabel),
        cell(term.deadline ? isoDate(term.deadline) : ''),
        statusCell,
        cell(term.reference ?? ''),
      );
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    box.replaceChildren(meta, wrap);
    show(box, true);
  }

  el('#btn-registerstatus').addEventListener('click', () => {
    const { companyId } = getContext();
    const ticket = regSeq.next();
    const btn = el<HTMLButtonElement>('#btn-registerstatus');
    const statusEl = el<HTMLParagraphElement>('#lookup-status');
    btn.disabled = true;
    setStatus(statusEl, t('Sjekker MVA-registerstatus …', 'Checking VAT Register status …'), 'ok');
    void getMvaRegisterStatus(companyId)
      .then((res) => {
        if (!regSeq.isCurrent(ticket)) return;
        setStatus(statusEl, '');
        renderRegisterStatus(res);
      })
      .catch((error: unknown) => {
        if (!regSeq.isCurrent(ticket)) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å hente MVA-registerstatus.', 'Could not fetch VAT Register status.'),
        );
      })
      .finally(() => {
        if (regSeq.isCurrent(ticket)) btn.disabled = false;
      });
  });

  el('#btn-innsendingsstatus').addEventListener('click', () => {
    const { companyId, year } = getContext();
    const ticket = subSeq.next();
    const btn = el<HTMLButtonElement>('#btn-innsendingsstatus');
    const statusEl = el<HTMLParagraphElement>('#lookup-status');
    btn.disabled = true;
    setStatus(
      statusEl,
      t(`Henter innsendingsstatus for ${year} …`, `Fetching filing status for ${year} …`),
      'ok',
    );
    void getMvaSubmissionStatus(companyId, year)
      .then((res) => {
        if (!subSeq.isCurrent(ticket)) return;
        setStatus(statusEl, '');
        renderSubmissionStatus(res);
      })
      .catch((error: unknown) => {
        if (!subSeq.isCurrent(ticket)) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å hente innsendingsstatus.', 'Could not fetch filing status.'),
        );
      })
      .finally(() => {
        if (subSeq.isCurrent(ticket)) btn.disabled = false;
      });
  });

  return {
    resetForYearChange(): void {
      subSeq.invalidate();
      show(el('#innsendingsstatus-result'), false);
      el<HTMLButtonElement>('#btn-innsendingsstatus').disabled = false;
      setStatus(el<HTMLParagraphElement>('#lookup-status'), '');
    },
  };
}

/** Wires Altinn VAT sync and XML comparison/import inside `#altinn-import-card`. */
export function mountAltinnImport(
  getContext: () => MvaSecondaryContext,
  onRefresh: () => Promise<void>,
): MvaAltinnImportController {
  const altinnSyncStatus = el<HTMLParagraphElement>('#altinn-sync-status');
  const altinnSyncCheckBtn = el<HTMLButtonElement>('#btn-altinn-sync-check');
  const altinnSyncApplyBtn = el<HTMLButtonElement>('#btn-altinn-sync-apply');
  const mvaXmlForm = el<HTMLFormElement>('#mva-xml-form');
  const mvaXmlFileInput = el<HTMLInputElement>('#mva-xml-file');
  const mvaXmlFiledOnInput = el<HTMLInputElement>('#mva-xml-filed-on');
  const mvaXmlPreviewBtn = el<HTMLButtonElement>('#btn-mva-xml-preview');
  const mvaXmlApplyBtn = el<HTMLButtonElement>('#btn-mva-xml-apply');
  const mvaXmlStatus = el<HTMLParagraphElement>('#mva-xml-status');
  const altinnSyncSeq = createRequestSequence();
  const xmlImportSeq = createRequestSequence();
  let syncBusy = false;
  let xmlBusy = false;

  function renderAltinnSyncResult(result: MvaAltinnSyncResult): void {
    const { yearClosed } = getContext();
    el('#altinn-sync-notice').textContent = result.notice ?? '';
    const sourcesEl = el('#altinn-sync-sources');
    if (result.sources_used.length > 0) {
      const names = result.sources_used.map(syncSourceLabel);
      sourcesEl.textContent = t(`Kilder: ${names.join(', ')}`, `Sources: ${names.join(', ')}`);
      show(sourcesEl, true);
    } else {
      sourcesEl.textContent = '';
      show(sourcesEl, false);
    }

    const wrap = el('#altinn-sync-table-wrap');
    if (result.terms.length === 0) {
      wrap.replaceChildren();
      show(wrap, false);
    } else {
      const table = document.createElement('table');
      table.className = 'data';
      const thead = document.createElement('thead');
      const headRow = document.createElement('tr');
      const headers: [string, string?][] = [
        [t('Termin', 'Period')],
        [t('Altinn-status', 'Altinn status')],
        [t('Beløp i Altinn', 'Amount in Altinn'), 'num'],
        [t('Beløp i Myntos', 'Amount in Myntos'), 'num'],
        [t('Status', 'Status')],
      ];
      for (const [label, cls] of headers) {
        const th = document.createElement('th');
        th.textContent = label;
        if (cls !== undefined) th.className = cls;
        headRow.append(th);
      }
      thead.append(headRow);

      const tbody = document.createElement('tbody');
      for (const term of result.terms) {
        const tr = document.createElement('tr');
        const altinnCell = document.createElement('td');
        if (term.altinn_status !== null) {
          const tone =
            term.altinn_status === 'levert'
              ? 'ok'
              : term.altinn_status === 'forfalt'
                ? 'error'
                : undefined;
          altinnCell.append(badge(lookupStatusLabel(term.altinn_status), tone));
          if (term.altinn_filed_on !== null) {
            const filedMeta = document.createElement('span');
            filedMeta.className = 'altinn-code-meta';
            filedMeta.textContent = isoDate(term.altinn_filed_on);
            altinnCell.append(filedMeta);
          }
        } else {
          altinnCell.textContent = t('Ikke hentet', 'Not fetched');
        }

        const altinnAmt =
          term.altinn_amount !== null ? signedAmountLabel(term.altinn_amount) : '–';
        const ledgerAmt = signedAmountLabel(term.ledger_amount);

        const stateCell = document.createElement('td');
        if (term.marked) {
          stateCell.append(badge(t('Merket nå', 'Marked now'), 'ok'));
        } else {
          const info = syncActionInfo(term.action);
          stateCell.append(badge(info.label, info.tone));
        }
        if (term.agrees === false) {
          tr.dataset.mismatch = 'true';
          stateCell.append(' ', badge(t('Avvik mot Myntos', 'Discrepancy vs. Myntos'), 'error'));
        }

        tr.append(
          cell(term.label),
          altinnCell,
          cell(altinnAmt, 'num'),
          cell(ledgerAmt, 'num'),
          stateCell,
        );
        tbody.append(tr);
      }
      table.append(thead, tbody);
      wrap.replaceChildren(table);
      show(wrap, true);
    }

    const canMark = result.dry_run && result.ready_to_mark_count > 0;
    if (canMark) {
      altinnSyncApplyBtn.textContent =
        result.ready_to_mark_count === 1
          ? t(
              'Merk 1 termin som levert fra annet program',
              'Mark 1 period as filed from another program',
            )
          : t(
              `Merk ${result.ready_to_mark_count} terminer som levert fra annet program`,
              `Mark ${result.ready_to_mark_count} periods as filed from another program`,
            );
    }
    show(altinnSyncApplyBtn, canMark);
    const altinnSettlementBox = el<HTMLInputElement>('#altinn-sync-book-settlement');
    const showAltinnSettlement = canMark && !yearClosed;
    altinnSettlementBox.checked = showAltinnSettlement;
    show(el('#altinn-sync-settlement-wrap'), showAltinnSettlement);
    show(el('#altinn-sync-result'), true);
  }

  function runAltinnSync(dryRun: boolean): void {
    const { companyId, year, naering, mayWrite } = getContext();
    if (!mayWrite || syncBusy) return;
    syncBusy = true;
    const ticket = altinnSyncSeq.next();
    altinnSyncCheckBtn.disabled = true;
    altinnSyncApplyBtn.disabled = true;
    setStatus(
      altinnSyncStatus,
      dryRun
        ? t(
            `Sjekker leverte terminer i Altinn for ${year} …`,
            `Checking submitted VAT periods in Altinn for ${year} …`,
          )
        : t(
            `Merker leverte terminer for ${year} …`,
            `Marking submitted VAT periods for ${year} …`,
          ),
      'ok',
    );
    const bookSettlement = !dryRun && el<HTMLInputElement>('#altinn-sync-book-settlement').checked;
    void syncMvaFromAltinn(companyId, {
      year,
      dry_run: dryRun,
      book_settlement: bookSettlement,
      naering,
    })
      .then(async (res) => {
        if (!altinnSyncSeq.isCurrent(ticket)) return;
        const notice = dryRun ? '' : (res.notice ?? '');
        setStatus(altinnSyncStatus, notice, 'ok');
        renderAltinnSyncResult(res);
        if (!dryRun && res.marked_count > 0) {
          await refreshSafely(onRefresh, () =>
            setStatus(altinnSyncStatus, refreshFailedNotice(notice), 'ok'),
          );
        }
      })
      .catch((error: unknown) => {
        if (!altinnSyncSeq.isCurrent(ticket)) return;
        setStatus(
          altinnSyncStatus,
          error instanceof ApiError
            ? error.message
            : dryRun
              ? t(
                  'Klarte ikke å sjekke leverte terminer i Altinn.',
                  'Could not check submitted VAT periods in Altinn.',
                )
              : t(
                  'Klarte ikke å merke terminene fra Altinn.',
                  'Could not mark the periods from Altinn.',
                ),
        );
      })
      .finally(() => {
        syncBusy = false;
        altinnSyncCheckBtn.disabled = false;
        altinnSyncApplyBtn.disabled = false;
      });
  }

  function renderXmlImportResult(res: MvaXmlImportResult): void {
    el('#mva-xml-summary').textContent = t(
      `${res.period_label}: XML viser ${signedAmountLabel(res.imported_fastsatt)}, Myntos viser ${signedAmountLabel(res.ledger_fastsatt)}.`,
      `${res.period_label}: XML shows ${signedAmountLabel(res.imported_fastsatt)}, Myntos shows ${signedAmountLabel(res.ledger_fastsatt)}.`,
    );
    const matchText = res.agrees
      ? t('Beløpene stemmer overens.', 'The amounts match.')
      : t(
          `Avvik på ${unsigned(res.difference)} mellom XML og Myntos.`,
          `Difference of ${unsigned(res.difference)} between XML and Myntos.`,
        );
    el('#mva-xml-meta').textContent = t(
      `Sendt dato ${isoDate(res.filed_on)}. ${matchText}`,
      `Filed on ${isoDate(res.filed_on)}. ${matchText}`,
    );

    const wrap = el('#mva-xml-table-wrap');
    if (res.lines.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'muted';
      empty.textContent = t(
        'Ingen mva-linjer i meldingen eller regnskapet for denne terminen.',
        'No VAT lines in the return or ledger for this period.',
      );
      wrap.replaceChildren(empty);
    } else {
      const table = document.createElement('table');
      table.className = 'data';
      const thead = document.createElement('thead');
      const headRow = document.createElement('tr');
      const headers: [string, string?][] = [
        [t('Mva-kode', 'VAT code')],
        [t('Grunnlag i XML', 'Basis in XML'), 'num'],
        [t('Mva i XML', 'VAT in XML'), 'num'],
        [t('Mva i Myntos', 'VAT in Myntos'), 'num'],
        [t('Avvik', 'Difference'), 'num'],
      ];
      for (const [label, cls] of headers) {
        const th = document.createElement('th');
        th.textContent = label;
        if (cls !== undefined) th.className = cls;
        headRow.append(th);
      }
      thead.append(headRow);

      const tbody = document.createElement('tbody');
      for (const line of res.lines) {
        const tr = document.createElement('tr');
        if (!line.matches) tr.dataset.mismatch = 'true';
        const codeCell = document.createElement('td');
        const strong = document.createElement('strong');
        strong.textContent = t(`Kode ${line.mva_kode}`, `Code ${line.mva_kode}`);
        codeCell.append(strong);
        const meta = document.createElement('span');
        meta.className = 'altinn-code-meta';
        meta.textContent =
          line.spesifikasjon !== null
            ? `${line.description} (${line.spesifikasjon})`
            : line.description;
        codeCell.append(meta);

        const diffCell = document.createElement('td');
        diffCell.className = 'num';
        if (line.matches) {
          diffCell.append(badge(t('Stemmer', 'Matches'), 'ok'));
        } else {
          diffCell.append(badge(kroner(line.difference), 'error'));
        }

        tr.append(
          codeCell,
          cell(line.imported_grunnlag === null ? '–' : kroner(line.imported_grunnlag), 'num'),
          cell(kroner(line.imported_mva), 'num'),
          cell(kroner(line.ledger_mva), 'num'),
          diffCell,
        );
        tbody.append(tr);
      }
      table.append(thead, tbody);
      wrap.replaceChildren(table);
    }

    if (res.already_filed_in_myntos) {
      el('#mva-xml-meta').append(' ', badge(t('Allerede sendt fra Myntos', 'Already submitted from Myntos'), 'ok'));
    } else if (res.marked) {
      el('#mva-xml-meta').append(' ', badge(t('Merket nå', 'Marked now'), 'ok'));
    } else if (res.already_marked_elsewhere) {
      el('#mva-xml-meta').append(' ', badge(t('Allerede merket som annet program', 'Already marked as another program'), 'ok'));
    }

    show(mvaXmlApplyBtn, res.dry_run && !res.already_closed);
    show(el('#mva-xml-result'), true);
  }

  function runXmlImport(dryRun: boolean): void {
    const { companyId, mayWrite } = getContext();
    if (!mayWrite || xmlBusy) return;
    const file = mvaXmlFileInput.files?.[0] ?? null;
    if (file === null) {
      setStatus(
        mvaXmlStatus,
        t('Velg en XML-fil (.xml) fra Altinn først.', 'Choose an XML file (.xml) from Altinn first.'),
      );
      return;
    }
    if (file.size === 0) {
      setStatus(mvaXmlStatus, t('XML-filen er tom.', 'The XML file is empty.'));
      return;
    }
    if (file.size > MAX_MVA_XML_BYTES) {
      setStatus(
        mvaXmlStatus,
        t(
          'XML-filen er større enn 10 MB og kan ikke lastes opp.',
          'The XML file exceeds 10 MB and cannot be uploaded.',
        ),
      );
      return;
    }
    const filedOn = mvaXmlFiledOnInput.value.trim() || null;
    xmlBusy = true;
    const ticket = xmlImportSeq.next();
    mvaXmlPreviewBtn.disabled = true;
    mvaXmlApplyBtn.disabled = true;
    setStatus(
      mvaXmlStatus,
      dryRun
        ? t(
            'Leser og sammenligner XML-filen mot regnskapet …',
            'Reading and comparing the XML file against the ledger …',
          )
        : t(
            'Merker terminen som sendt fra annet program …',
            'Marking the period as filed from another program …',
          ),
      'ok',
    );
    const bookSettlement = !dryRun && el<HTMLInputElement>('#mva-xml-book-settlement').checked;
    void importMvaXml(companyId, file, {
      filed_on: filedOn,
      dry_run: dryRun,
      book_settlement: bookSettlement,
    })
      .then(async (res) => {
        if (!xmlImportSeq.isCurrent(ticket)) return;
        const markedMsg = dryRun
          ? ''
          : t(
              'Terminen er merket som sendt fra et annet program med beløpet fra XML-filen.',
              'The period has been marked as filed from another program with the amount from the XML file.',
            );
        setStatus(mvaXmlStatus, markedMsg, 'ok');
        renderXmlImportResult(res);
        if (!dryRun && res.marked) {
          await refreshSafely(onRefresh, () =>
            setStatus(mvaXmlStatus, refreshFailedNotice(markedMsg), 'ok'),
          );
        }
      })
      .catch((error: unknown) => {
        if (!xmlImportSeq.isCurrent(ticket)) return;
        setStatus(
          mvaXmlStatus,
          error instanceof ApiError
            ? error.message
            : dryRun
              ? t(
                  'Klarte ikke å lese mva-meldingen fra XML.',
                  'Could not read the VAT return from XML.',
                )
              : t(
                  'Klarte ikke å merke terminen fra XML.',
                  'Could not mark the period from XML.',
                ),
        );
      })
      .finally(() => {
        xmlBusy = false;
        mvaXmlPreviewBtn.disabled = false;
        mvaXmlApplyBtn.disabled = false;
      });
  }

  altinnSyncCheckBtn.addEventListener('click', () => runAltinnSync(true));
  altinnSyncApplyBtn.addEventListener('click', () => runAltinnSync(false));
  mvaXmlForm.addEventListener('submit', (event) => {
    event.preventDefault();
    runXmlImport(true);
  });
  mvaXmlApplyBtn.addEventListener('click', () => runXmlImport(false));
  mvaXmlFileInput.addEventListener('change', () => {
    xmlImportSeq.invalidate();
    show(mvaXmlApplyBtn, false);
    show(el('#mva-xml-result'), false);
    setStatus(mvaXmlStatus, '');
  });

  return {
    resetForYearChange(): void {
      altinnSyncSeq.invalidate();
      show(el('#altinn-sync-result'), false);
      show(altinnSyncApplyBtn, false);
      setStatus(altinnSyncStatus, '');
    },
  };
}
