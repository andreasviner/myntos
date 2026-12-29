/**
 * Main controller for `/amelding/` (extracted from `amelding.astro` to keep
 * the page template concise and modular).
 */

import { parseOreBigInt } from '../amount';
import {
  ApiError,
  fetchA07Reconciliation,
  fetchAmeldingPreviewXml,
  fetchSammenstillingPdf,
  getAmeldingOverview,
  getAmeldingReconciliation,
  listSammenstilling,
  previewAmelding,
  submitAmelding,
  type AmeldingOverview,
  type AmeldingPreview,
  type AmeldingReconciliation,
  type Company,
  type SammenstillingList,
} from '../api';
import {
  BANK_KID_WARNING,
  FORSKUDDSTREKK_2026_INFO,
  ameldingStatusMeta,
  formatAccountNumber,
  hasDiscrepancy,
  incomeDescriptionLabel,
  periodFromHash,
  reconciliationSourceLabel,
  sammenstillingYearFromLocation,
} from '../amelding';
import { createRequestSequence } from '../async_guards';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show, tableCell as cell, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import {
  companyOrgnrLabel,
  formatDecimalDisplay,
  formatDecimalInput,
  isoDate,
  kroner,
  orgnummer,
  osloToday,
} from '../format';
import { t } from '../i18n';
import { MONTH_NAMES } from '../lonn';
import { parseMonthInput, parseYearInput } from '../lonn_page/form_validation';
import { canInCompany, loadSession, redirectToLogin } from '../session';
import { mountAmeldingA07Import } from './a07_import';
import {
  AMELDING_DEFAULT_SEND_LABEL,
  AmeldingPreviewState,
  formatAmeldingSendLabel,
  type AmeldingSendContext,
} from './preview_state';
import { mountAmeldingSubmissions } from './submissions';

function populateMonthOptions(sel: HTMLSelectElement): void {
  sel.replaceChildren(
    ...MONTH_NAMES.map((name, idx) => {
      const opt = document.createElement('option');
      opt.value = String(idx + 1);
      opt.textContent = `${idx + 1}. ${name}`;
      return opt;
    }),
  );
}

export function initAmeldingPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const sendStatus = el<HTMLParagraphElement>('#am-send-status');
  const recStatus = el<HTMLParagraphElement>('#rec-status');
  const amYearInput = el<HTMLInputElement>('#am-year');
  const amMonthSelect = el<HTMLSelectElement>('#am-month');
  const amRefreshBtn = el<HTMLButtonElement>('#am-refresh-btn');
  const amDownloadXmlBtn = el<HTMLButtonElement>('#am-download-xml');
  const amSendBtn = el<HTMLButtonElement>('#am-send-btn');

  let company: Company;
  let overview: AmeldingOverview;
  const previewState = new AmeldingPreviewState();
  const overviewSeq = createRequestSequence();
  const recSeq = createRequestSequence();
  const samSeq = createRequestSequence();
  let fetchingA07 = false;
  let downloadingPreviewXml = false;

  const mayWrite = (): boolean =>
    Boolean(company && overview) && canInCompany(company, 'ledger:write');

  const submissions = mountAmeldingSubmissions({
    getCompany: () => company,
    getOverview: () => overview,
    mayWrite,
    onChanged: async () => {
      await Promise.all([refreshOverview(), loadReconciliation()]);
    },
  });

  const a07Import = mountAmeldingA07Import({
    getCompany: () => company,
    getOverview: () => overview,
    mayWrite,
    onImported: async () => {
      await Promise.all([
        refreshOverview(),
        loadPreview(),
        loadReconciliation(),
        loadSammenstilling(),
      ]);
    },
  });

  function populateDefaults(): void {
    el('#reform-info').textContent = FORSKUDDSTREKK_2026_INFO;
    el('#bank-kid-warning').textContent = BANK_KID_WARNING;
    const [yStr, mStr] = osloToday().split('-');
    const y = Number(yStr);
    const m = Number(mStr);
    const wantedPeriod = periodFromHash(window.location.hash);
    const wantedSamYear = sammenstillingYearFromLocation(
      window.location.search,
      window.location.hash,
    );
    const amYear = wantedPeriod?.year ?? y;
    const amMonth = wantedPeriod?.month ?? m;
    amYearInput.value = String(amYear);
    el<HTMLInputElement>('#rec-year').value = String(y);
    el<HTMLInputElement>('#a07-year').value = String(y);
    el<HTMLInputElement>('#a07-from').value = '1';
    el<HTMLInputElement>('#a07-to').value = String(m);
    el<HTMLInputElement>('#sam-year').value = String(wantedSamYear ?? y);

    populateMonthOptions(amMonthSelect);
    amMonthSelect.value = String(amMonth);

    const prevMonth = m === 1 ? 12 : m - 1;
    const prevYear = m === 1 ? y - 1 : y;
    el<HTMLInputElement>('#ew-year').value = String(prevYear);
    const ewMonthSel = el<HTMLSelectElement>('#ew-month');
    populateMonthOptions(ewMonthSel);
    ewMonthSel.value = String(prevMonth);
    submissions.syncElsewhereFiledDateDefault();
  }

  function sendContextFor(year: number, month: number): AmeldingSendContext {
    const markedElsewhere = overview.submissions.some(
      (s) => s.status === 'annet_program' && s.year === year && s.month === month,
    );
    return {
      writable: mayWrite(),
      systembrukerReady: overview.systembruker_amelding_klar,
      markedElsewhere,
    };
  }

  function clearPreviewUi(showStaleHint: boolean): void {
    el('#am-blocking').replaceChildren();
    el('#am-notes').replaceChildren();
    show(el('#am-blocking'), false);
    show(el('#am-notes'), false);
    show(el('#am-totals'), false);
    for (const id of [
      '#am-orgnrs',
      '#am-total-gross',
      '#am-total-tax',
      '#am-total-aga',
      '#am-tax-due',
      '#am-aga-due',
    ]) {
      el(id).textContent = '';
    }
    el('#am-recipients-body').replaceChildren();
    show(el('#am-recipients-wrap'), false);
    show(el('#am-recipients-empty'), false);
    show(el('#am-send-actions'), false);
    amDownloadXmlBtn.disabled = true;
    amSendBtn.disabled = true;
    amSendBtn.textContent = AMELDING_DEFAULT_SEND_LABEL;
    show(el('#am-elsewhere-hint'), false);
    show(el('#am-sysuser-hint'), false);
    show(el('#am-stale-hint'), showStaleHint);
  }

  function handlePeriodChanged(): void {
    if (previewState.isSubmitting()) return;
    const selYear = parseYearInput(amYearInput.value);
    const selMonth = parseMonthInput(amMonthSelect.value);
    if (previewState.matchesSelected(selYear, selMonth)) return;
    submissions.stopPolling();
    previewState.invalidate();
    setStatus(sendStatus, '');
    clearPreviewUi(true);
  }

  function renderPreview(prev: AmeldingPreview): void {
    const blocking = prev.findings.filter((f) => f.blocking);
    const notes = prev.findings.filter((f) => !f.blocking);

    show(el('#am-stale-hint'), false);
    el('#am-blocking').replaceChildren(
      ...blocking.map((f) => {
        const li = document.createElement('li');
        li.textContent = f.message;
        return li;
      }),
    );
    show(el('#am-blocking'), blocking.length > 0);

    el('#am-notes').replaceChildren(
      ...notes.map((f) => {
        const li = document.createElement('li');
        li.textContent = f.message;
        return li;
      }),
    );
    show(el('#am-notes'), notes.length > 0);

    el('#am-orgnrs').textContent =
      `${orgnummer(prev.opplysningspliktig_orgnr)} / ` +
      (prev.virksomhet_orgnr ? orgnummer(prev.virksomhet_orgnr) : 'mangler underenhet');
    el('#am-total-gross').textContent = kroner(prev.total_gross);
    el('#am-total-tax').textContent = kroner(prev.total_forskuddstrekk);
    const navAgaOre = parseOreBigInt(prev.nav_refund_aga_amount ?? '0');
    el('#am-total-aga').textContent =
      navAgaOre > 0n
        ? `${kroner(prev.total_aga)} (etter NAV-refusjon AGA -${kroner(prev.nav_refund_aga_amount ?? '0.00')})`
        : kroner(prev.total_aga);
    el('#am-tax-due').textContent = prev.expected_forskuddstrekk_due_date
      ? `${isoDate(prev.expected_forskuddstrekk_due_date)} (konto ${formatAccountNumber(prev.payment_account)})`
      : 'Ingen utbetaling i perioden';
    el('#am-aga-due').textContent = isoDate(prev.expected_aga_due_date);
    show(el('#am-totals'), true);

    el('#am-recipients-body').replaceChildren(
      ...prev.inntektsmottakere.map((rec) => {
        const tr = document.createElement('tr');
        const afText = rec.arbeidsforhold.length
          ? rec.arbeidsforhold
              .map((a) => {
                const pct = formatDecimalInput(a.fte_percent);
                if (a.occupation_code) {
                  return t(
                    `${a.arbeidsforhold_id} (${pct} %, kode ${a.occupation_code})`,
                    `${a.arbeidsforhold_id} (${pct}%, code ${a.occupation_code})`,
                  );
                }
                return t(
                  `${a.arbeidsforhold_id} (${pct} %, mangler yrkeskode)`,
                  `${a.arbeidsforhold_id} (${pct}%, missing occupation code)`,
                );
              })
              .join(', ')
          : t('Ingen', 'None');
        const incText = rec.inntekter.length
          ? rec.inntekter
              .map((i) => {
                const label = incomeDescriptionLabel(i.beskrivelse);
                const qtySuffix =
                  i.antall && Number(i.antall) > 0
                    ? i.beskrivelse === 'kilometergodtgjoerelseBil'
                      ? ` (${formatDecimalDisplay(i.antall)} km)`
                      : ` (${formatDecimalDisplay(i.antall)} t)`
                    : '';
                const taxSuffix =
                  !i.trekkpliktig && !i.utloeser_arbeidsgiveravgift ? ' [trekkfri]' : '';
                return `${label}${qtySuffix}${taxSuffix}: ${kroner(i.beloep)}`;
              })
              .join(', ')
          : '0 kr (kun arbeidsforhold)';
        const nameTd = cell(`${rec.full_name} (${rec.fnr_masked})`);
        nameTd.setAttribute('data-no-translate', '');
        tr.append(
          nameTd,
          cell(afText),
          cell(incText),
          cell(kroner(rec.forskuddstrekk), 'num'),
          cell(kroner(rec.gross_total), 'num'),
        );
        return tr;
      }),
    );
    show(el('#am-recipients-wrap'), prev.inntektsmottakere.length > 0);
    show(el('#am-recipients-empty'), prev.inntektsmottakere.length === 0);

    const ctx = sendContextFor(prev.year, prev.month);
    const selYear = parseYearInput(amYearInput.value);
    const selMonth = parseMonthInput(amMonthSelect.value);
    show(el('#am-send-actions'), ctx.writable && prev.submittable);
    amDownloadXmlBtn.disabled = downloadingPreviewXml || !ctx.writable || !prev.submittable;

    amSendBtn.textContent = formatAmeldingSendLabel(prev.year, prev.month);
    amSendBtn.disabled = !previewState.canSubmit(selYear, selMonth, ctx);
    show(el('#am-elsewhere-hint'), ctx.markedElsewhere);
    show(el('#am-sysuser-hint'), ctx.writable && !ctx.systembrukerReady && !ctx.markedElsewhere);
  }

  function renderReconciliation(rec: AmeldingReconciliation): void {
    el('#rec-source-hint').textContent =
      `${reconciliationSourceLabel(rec.source)}` +
      (rec.a07_reference ? ` (ref. ${rec.a07_reference})` : '') +
      '.';
    show(el('#rec-fetch-a07-btn'), mayWrite() && overview.systembruker_avstemming_klar);

    const discList = el('#rec-discrepancies');
    discList.replaceChildren(
      ...rec.discrepancies.map((msg) => {
        const li = document.createElement('li');
        li.textContent = msg;
        return li;
      }),
    );
    show(discList, rec.discrepancies.length > 0);

    const rows: Array<[string, string, string, string, string]> = [
      ['Bruttolønn', '5000 Lønn til ansatte', rec.reported_gross, rec.ledger_5000, rec.diff_gross],
      [
        'Forskuddstrekk',
        '2600 Forskuddstrekk',
        rec.reported_forskuddstrekk,
        rec.ledger_2600,
        rec.diff_forskuddstrekk,
      ],
      [
        'Arbeidsgiveravgift',
        '2770 Skyldig arbeidsgiveravgift',
        rec.reported_aga,
        rec.ledger_2770,
        rec.diff_aga,
      ],
    ];
    el('#rec-body').replaceChildren(
      ...rows.map(([label, account, reported, ledgerVal, diff]) => {
        const tr = document.createElement('tr');
        const diffCls = hasDiscrepancy(diff) ? 'num diff-bad' : 'num diff-ok';
        tr.append(
          cell(label),
          cell(account),
          cell(kroner(reported), 'num'),
          cell(kroner(ledgerVal), 'num'),
          cell(kroner(diff), diffCls),
        );
        return tr;
      }),
    );
  }

  function renderSammenstilling(data: SammenstillingList): void {
    el('#sam-body').replaceChildren(
      ...data.employees.map((emp) => {
        const tr = document.createElement('tr');
        const nameTd = cell(`${emp.employee_name} (${emp.fnr_masked})`);
        nameTd.setAttribute('data-no-translate', '');
        tr.append(
          nameTd,
          cell(String(emp.months_paid), 'num'),
          cell(kroner(emp.total_gross), 'num'),
          cell(kroner(emp.total_forskuddstrekk), 'num'),
          cell(kroner(emp.total_feriepenger_basis), 'num'),
        );
        const td = document.createElement('td');
        const pdfBtn = document.createElement('button');
        pdfBtn.type = 'button';
        pdfBtn.className = 'btn btn-ghost btn-small';
        pdfBtn.textContent = 'Last ned PDF';
        let downloading = false;
        pdfBtn.addEventListener('click', () => {
          if (downloading || !company) return;
          downloading = true;
          pdfBtn.disabled = true;
          pdfBtn.setAttribute('aria-busy', 'true');
          setStatus(pageStatus, '');
          const filename = sanitizeDownloadFilename(
            `sammenstillingsoppgave-${data.year}-${emp.employee_id}.pdf`,
            `sammenstillingsoppgave-${emp.employee_id}.pdf`,
          );
          void fetchSammenstillingPdf(company.id, emp.employee_id, data.year)
            .then((blob) => triggerBlobDownload(blob, filename, 4000))
            .catch((err: unknown) => {
              setStatus(
                pageStatus,
                err instanceof ApiError
                  ? err.message
                  : t(
                      'Klarte ikke å laste ned sammenstillingsoppgaven.',
                      'Could not download the annual income statement.',
                    ),
              );
            })
            .finally(() => {
              downloading = false;
              pdfBtn.disabled = false;
              pdfBtn.removeAttribute('aria-busy');
            });
        });
        td.append(pdfBtn);
        tr.append(td);
        return tr;
      }),
    );
    show(el('#sam-wrap'), data.employees.length > 0);
    show(el('#sam-empty'), data.employees.length === 0);
  }

  async function loadPreview(): Promise<boolean> {
    if (!company || !overview || previewState.isSubmitting()) return false;
    const year = parseYearInput(amYearInput.value);
    const month = parseMonthInput(amMonthSelect.value);
    if (year === null || month === null) {
      previewState.invalidate();
      clearPreviewUi(false);
      setStatus(
        sendStatus,
        t(
          'Oppgi gyldig år (2020–2100) og måned (1–12) før du oppdaterer forhåndsvisningen.',
          'Enter a valid year (2020–2100) and month (1–12) before refreshing the preview.',
        ),
      );
      return false;
    }
    const token = previewState.beginPreview(year, month);
    clearPreviewUi(false);
    try {
      const prev = await previewAmelding(company.id, year, month);
      if (!previewState.commitPreview(token, prev)) return false;
      renderPreview(prev);
      return true;
    } catch (err: unknown) {
      if (!previewState.isCurrent(token)) return false;
      throw err;
    }
  }

  async function loadReconciliation(): Promise<void> {
    if (!company || !overview) return;
    const year = parseYearInput(el<HTMLInputElement>('#rec-year').value);
    const from = parseMonthInput(el<HTMLInputElement>('#rec-from').value);
    const to = parseMonthInput(el<HTMLInputElement>('#rec-to').value);
    if (year === null || from === null || to === null || from > to) {
      recSeq.invalidate();
      setStatus(
        recStatus,
        t(
          'Oppgi gyldig år (2020–2100) og månedsintervall (1–12, fra må være før eller lik til).',
          'Enter a valid year (2020–2100) and month range (1–12, start month must not exceed end month).',
        ),
      );
      return;
    }
    const ticket = recSeq.next();
    try {
      const rec = await getAmeldingReconciliation(company.id, year, from, to);
      if (!recSeq.isCurrent(ticket)) return;
      renderReconciliation(rec);
    } catch (err: unknown) {
      if (!recSeq.isCurrent(ticket)) return;
      throw err;
    }
  }

  async function loadSammenstilling(): Promise<void> {
    if (!company) return;
    const year = parseYearInput(el<HTMLInputElement>('#sam-year').value);
    if (year === null) {
      samSeq.invalidate();
      setStatus(
        pageStatus,
        t(
          'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
          'Enter a valid income year between 2020 and 2100.',
        ),
      );
      return;
    }
    const ticket = samSeq.next();
    try {
      const data = await listSammenstilling(company.id, year);
      if (!samSeq.isCurrent(ticket)) return;
      renderSammenstilling(data);
    } catch (err: unknown) {
      if (!samSeq.isCurrent(ticket)) return;
      throw err;
    }
  }

  async function refreshOverview(): Promise<void> {
    const ticket = overviewSeq.next();
    const nextOverview = await getAmeldingOverview(company.id);
    if (!overviewSeq.isCurrent(ticket)) return;
    overview = nextOverview;
    submissions.render(overview.submissions);
    a07Import.renderAccess();
    const current = previewState.currentPreview();
    const selYear = parseYearInput(amYearInput.value);
    const selMonth = parseMonthInput(amMonthSelect.value);
    if (current !== null && previewState.matchesSelected(selYear, selMonth)) {
      renderPreview(current);
    }
  }

  amYearInput.addEventListener('input', handlePeriodChanged);
  amYearInput.addEventListener('change', handlePeriodChanged);
  amMonthSelect.addEventListener('change', handlePeriodChanged);

  amDownloadXmlBtn.addEventListener('click', () => {
    if (downloadingPreviewXml || !mayWrite()) return;
    const current = previewState.currentPreview();
    if (current === null || !current.submittable) return;
    downloadingPreviewXml = true;
    amDownloadXmlBtn.disabled = true;
    amDownloadXmlBtn.setAttribute('aria-busy', 'true');
    setStatus(sendStatus, '');
    const filename = sanitizeDownloadFilename(
      `amelding-${current.year}-${String(current.month).padStart(2, '0')}.xml`,
      'amelding.xml',
    );
    void fetchAmeldingPreviewXml(company.id, current.year, current.month)
      .then((blob) => triggerBlobDownload(blob, filename, 4000))
      .catch((err: unknown) => {
        setStatus(
          sendStatus,
          err instanceof ApiError
            ? err.message
            : t('Klarte ikke å laste ned A02 XML.', 'Could not download A02 XML.'),
        );
      })
      .finally(() => {
        downloadingPreviewXml = false;
        amDownloadXmlBtn.removeAttribute('aria-busy');
        const latest = previewState.currentPreview();
        amDownloadXmlBtn.disabled = latest === null || !latest.submittable || !mayWrite();
      });
  });

  amRefreshBtn.addEventListener('click', () => {
    if (previewState.isSubmitting()) return;
    submissions.stopPolling();
    setStatus(sendStatus, '');
    void loadPreview()
      .then((loaded) => {
        const current = previewState.currentPreview();
        if (loaded && current !== null) {
          submissions.maybeAutoPoll(current.year, current.month);
        }
      })
      .catch((err: unknown) => {
        setStatus(
          sendStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å laste forhåndsvisningen.',
        );
      });
  });

  amSendBtn.addEventListener('click', () => {
    if (previewState.isSubmitting() || !mayWrite()) return;
    submissions.stopPolling();
    const selYear = parseYearInput(amYearInput.value);
    const selMonth = parseMonthInput(amMonthSelect.value);
    const current = previewState.currentPreview();
    if (current === null) {
      amSendBtn.disabled = true;
      setStatus(
        sendStatus,
        t(
          'Forhåndsvis valgt periode før du sender a-melding.',
          'Preview the selected period before submitting A-melding.',
        ),
      );
      return;
    }
    const target = previewState.targetForSubmit(
      selYear,
      selMonth,
      sendContextFor(current.year, current.month),
    );
    if (target === null) {
      amSendBtn.disabled = true;
      setStatus(
        sendStatus,
        t(
          'Forhåndsvis valgt periode før du sender a-melding.',
          'Preview the selected period before submitting A-melding.',
        ),
      );
      return;
    }
    previewState.setSubmitting(true);
    amSendBtn.disabled = true;
    amRefreshBtn.disabled = true;
    amYearInput.disabled = true;
    amMonthSelect.disabled = true;
    setStatus(sendStatus, '');
    void submitAmelding(company.id, target.year, target.month)
      .then(async (sub) => {
        const willPoll =
          sub.status === 'sendt' &&
          Boolean(sub.forsendelses_id) &&
          overview.systembruker_amelding_klar;
        setStatus(
          sendStatus,
          willPoll
            ? `A-melding for ${sub.period} er sendt til Skatteetaten. A03-tilbakemelding hentes automatisk.`
            : `A-melding for ${sub.period} er sendt til Skatteetaten (status: ${ameldingStatusMeta(sub.status).label}).`,
          'ok',
        );
        if (willPoll) {
          submissions.startPolling(sub, 3500);
        }
        await Promise.all([refreshOverview(), loadReconciliation()]).catch(() => undefined);
      })
      .catch((err: unknown) => {
        setStatus(
          sendStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å sende a-meldingen.',
        );
      })
      .finally(() => {
        previewState.setSubmitting(false);
        amRefreshBtn.disabled = false;
        amYearInput.disabled = false;
        amMonthSelect.disabled = false;
        const stillCurrent = previewState.currentPreview();
        const nowYear = parseYearInput(amYearInput.value);
        const nowMonth = parseMonthInput(amMonthSelect.value);
        if (stillCurrent !== null && previewState.matchesSelected(nowYear, nowMonth)) {
          renderPreview(stillCurrent);
        } else {
          amSendBtn.disabled = true;
        }
      });
  });

  el('#rec-load-btn').addEventListener('click', () => {
    setStatus(recStatus, '');
    void loadReconciliation().catch((err: unknown) => {
      setStatus(
        recStatus,
        err instanceof ApiError ? err.message : 'Klarte ikke å laste avstemmingen.',
      );
    });
  });

  el('#rec-fetch-a07-btn').addEventListener('click', () => {
    if (fetchingA07 || !mayWrite()) return;
    const year = parseYearInput(el<HTMLInputElement>('#rec-year').value);
    const from = parseMonthInput(el<HTMLInputElement>('#rec-from').value);
    const to = parseMonthInput(el<HTMLInputElement>('#rec-to').value);
    if (year === null || from === null || to === null || from > to) {
      setStatus(
        recStatus,
        t(
          'Oppgi gyldig år (2020–2100) og månedsintervall (1–12, fra må være før eller lik til).',
          'Enter a valid year (2020–2100) and month range (1–12, start month must not exceed end month).',
        ),
      );
      return;
    }
    const btn = el<HTMLButtonElement>('#rec-fetch-a07-btn');
    fetchingA07 = true;
    btn.disabled = true;
    setStatus(recStatus, '');
    const ticket = recSeq.next();
    void fetchA07Reconciliation(company.id, year, from, to)
      .then((rec) => {
        if (!recSeq.isCurrent(ticket)) return;
        renderReconciliation(rec);
        const synced = rec.synced_external_count ?? 0;
        if (synced > 0) {
          const monthText = synced === 1 ? '1 tidligere måned' : `${synced} tidligere måneder`;
          setStatus(
            recStatus,
            rec.is_balanced
              ? `Hentet A07 fra Skatteetaten. Tallene stemmer mot regnskapet (0,00 kr avvik), og ${monthText} ble bekreftet.`
              : `Hentet A07 fra Skatteetaten og bekreftet ${monthText}. Se avvikene som er markert under.`,
            rec.is_balanced ? 'ok' : undefined,
          );
          return refreshOverview().catch(() => undefined);
        }
        setStatus(
          recStatus,
          rec.is_balanced
            ? 'Hentet A07 fra Skatteetaten. Tallene stemmer mot regnskapet (0,00 kr avvik).'
            : 'Hentet A07 fra Skatteetaten. Se avvikene som er markert under.',
          rec.is_balanced ? 'ok' : undefined,
        );
      })
      .catch((err: unknown) => {
        if (!recSeq.isCurrent(ticket)) return;
        setStatus(
          recStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å hente A07 fra Skatteetaten.',
        );
      })
      .finally(() => {
        fetchingA07 = false;
        btn.disabled = false;
      });
  });

  el('#sam-load-btn').addEventListener('click', () => {
    void loadSammenstilling().catch((err: unknown) => {
      setStatus(
        pageStatus,
        err instanceof ApiError ? err.message : 'Klarte ikke å laste sammenstillingsoppgavene.',
      );
    });
  });

  populateDefaults();
  window.addEventListener('pagehide', () => {
    submissions.stopPolling();
    submissions.scrubSensitiveInputs();
    a07Import.scrubSensitiveInputs();
  });
  window.addEventListener('beforeunload', submissions.stopPolling);

  window.addEventListener('hashchange', () => {
    if (previewState.isSubmitting()) return;
    const wantedPeriod = periodFromHash(window.location.hash);
    if (wantedPeriod !== null) {
      submissions.stopPolling();
      previewState.invalidate();
      clearPreviewUi(false);
      amYearInput.value = String(wantedPeriod.year);
      amMonthSelect.value = String(wantedPeriod.month);
      if (company !== undefined && overview !== undefined) {
        void loadPreview()
          .then((loaded) => {
            const current = previewState.currentPreview();
            if (loaded && current !== null) {
              submissions.maybeAutoPoll(current.year, current.month);
            }
          })
          .catch(() => undefined);
      }
    }
  });

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const chosen = currentCompany(companies);
      if (chosen === undefined) return;
      company = chosen;
      el('#orgnr').textContent = companyOrgnrLabel(company.orgnr);
      if (!canInCompany(company, 'ledger:read')) {
        setStatus(
          pageStatus,
          t(
            'Du har ikke tilgang til a-melding for dette selskapet.',
            'You do not have access to A-melding for this company.',
          ),
        );
        return;
      }
      await refreshOverview();
      await Promise.all([loadPreview(), loadReconciliation(), loadSammenstilling()]);
      show(el('#content'), true);
      const current = previewState.currentPreview();
      if (current !== null) {
        submissions.maybeAutoPoll(current.year, current.month);
      }
      if (window.location.hash === '#sammenstilling') {
        el('#sammenstilling').scrollIntoView();
      }
    } catch (err: unknown) {
      setStatus(
        pageStatus,
        err instanceof ApiError ? err.message : 'Klarte ikke å laste a-meldingssiden.',
      );
    } finally {
      el('#loading').hidden = true;
    }
  });
}
