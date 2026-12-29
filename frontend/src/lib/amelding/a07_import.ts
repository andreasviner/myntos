/**
 * Altinn A07 / PDF import card controller (`#import-a07`) extracted from `/amelding/`.
 */

import { formatA07Period } from '../amelding';
import { ApiError, type AmeldingOverview, type Company } from '../api';
import {
  importA07FromFile,
  importA07FromSkatteetaten,
  type A07ImportResult,
} from '../api_a07_import';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show, tableCell as cell } from '../dom';
import { formatDecimalInput, kroner, orgnummer } from '../format';
import { t } from '../i18n';
import { parseMonthInput, parseYearInput } from '../lonn_page/form_validation';

export interface A07ImportDeps {
  getCompany: () => Company;
  getOverview: () => AmeldingOverview;
  mayWrite: () => boolean;
  onImported: () => Promise<void>;
}

export interface A07ImportController {
  renderAccess(): void;
  scrubSensitiveInputs(): void;
}

function formatA07SettingsSummary(res: A07ImportResult): string {
  const parts: string[] = [];
  if (res.virksomhet_orgnr) parts.push(orgnummer(res.virksomhet_orgnr));
  if (res.aga_zone) parts.push(`Sone ${res.aga_zone}`);
  if (parts.length === 0) return 'Ingen endring';
  const joined = parts.join(' · ');
  return res.will_update_settings ? `${joined} (oppdateres)` : joined;
}

export function mountAmeldingA07Import(deps: A07ImportDeps): A07ImportController {
  const a07Status = el<HTMLParagraphElement>('#a07-status');
  const previewSeq = createRequestSequence();
  let a07Mode: 'live' | 'file' = 'file';
  let a07ModeInitialized = false;
  let a07LastPreview: A07ImportResult | null = null;
  let a07PreviewPeriod: { year: number; from: number; to: number } | null = null;
  let a07SelectedFile: File | null = null;
  let importing = false;

  function clearFileInput(): void {
    a07SelectedFile = null;
    el<HTMLInputElement>('#a07-file').value = '';
  }

  function resetPreviewButtons(): void {
    const liveBtn = el<HTMLButtonElement>('#a07-preview-live-btn');
    const fileBtn = el<HTMLButtonElement>('#a07-preview-file-btn');
    liveBtn.textContent = 'Forhåndsvis import';
    fileBtn.textContent = 'Forhåndsvis import';
    const liveReady = Boolean(deps.getOverview()?.systembruker_avstemming_klar);
    liveBtn.disabled = importing || !liveReady;
    fileBtn.disabled = importing;
  }

  function invalidatePreview(): void {
    previewSeq.invalidate();
    a07LastPreview = null;
    a07PreviewPeriod = null;
    show(el('#a07-preview'), false);
    if (!importing) resetPreviewButtons();
  }

  function scrubSensitiveInputs(): void {
    invalidatePreview();
    clearFileInput();
  }

  function setMode(mode: 'live' | 'file'): void {
    if (importing) return;
    a07Mode = mode;
    el('#a07-mode-live').setAttribute('aria-pressed', String(mode === 'live'));
    el('#a07-mode-file').setAttribute('aria-pressed', String(mode === 'file'));
    show(el('#a07-panel-live'), mode === 'live');
    show(el('#a07-panel-file'), mode === 'file');
    invalidatePreview();
    show(el('#a07-done'), false);
    setStatus(a07Status, '');
  }

  function renderAccess(): void {
    const writable = deps.mayWrite();
    show(el('#import-a07'), writable);
    show(el('#amelding-outside-hint'), writable);
    if (!writable) return;
    const liveReady = deps.getOverview().systembruker_avstemming_klar;
    el<HTMLButtonElement>('#a07-preview-live-btn').disabled = !liveReady;
    show(el('#a07-live-disabled-hint'), !liveReady);
    if (!a07ModeInitialized) {
      a07ModeInitialized = true;
      setMode(liveReady ? 'live' : 'file');
    }
  }

  function renderPreview(res: A07ImportResult): void {
    a07LastPreview = res;
    show(el('#a07-done'), false);

    const warnList = el('#a07-warnings');
    warnList.replaceChildren(
      ...res.warnings.map((msg) => {
        const li = document.createElement('li');
        li.textContent = msg;
        return li;
      }),
    );
    show(warnList, res.warnings.length > 0);

    el('#a07-sum-period').textContent = formatA07Period(res.year, res.month_from, res.month_to);
    el('#a07-sum-settings').textContent = formatA07SettingsSummary(res);
    el('#a07-sum-employees').textContent =
      `${res.employees_created} nye · ${res.employees_existing} eksisterer`;
    el('#a07-sum-employments').textContent =
      `${res.employments_created} nye · ${res.employments_existing} eksisterer`;
    el('#a07-sum-gross').textContent = kroner(res.sum_gross);
    el('#a07-sum-tax').textContent = kroner(res.sum_forskuddstrekk);
    el('#a07-sum-aga').textContent = kroner(res.sum_aga);

    el('#a07-recipients-body').replaceChildren(
      ...res.recipients.map((rec) => {
        const tr = document.createElement('tr');
        const afText = rec.employments.length
          ? rec.employments
              .map((a) => {
                const occPart = a.occupation_code
                  ? t(`, kode ${a.occupation_code}`, `, code ${a.occupation_code}`)
                  : t(', mangler yrkeskode', ', missing occupation code');
                return `${a.arbeidsforhold_id} (${formatDecimalInput(a.fte_percent)} %${occPart})`;
              })
              .join(', ')
          : 'Ingen arbeidsforhold';

        const statusTd = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        if (rec.action === 'opprettes') {
          badge.dataset.tone = 'positive';
          badge.textContent = 'Ny';
        } else if (rec.action === 'ugyldig_fnr') {
          badge.dataset.tone = 'negative';
          badge.textContent = 'Ugyldig fnr';
        } else {
          badge.textContent = 'Eksisterer';
        }
        statusTd.append(badge);

        const nameTd = cell(rec.full_name);
        nameTd.setAttribute('data-no-translate', '');
        const fnrTd = cell(rec.fnr_masked, 'mono-cell');
        fnrTd.setAttribute('data-no-translate', '');
        tr.append(
          nameTd,
          fnrTd,
          cell(afText),
          cell(kroner(rec.gross_total), 'num'),
          cell(kroner(rec.forskuddstrekk), 'num'),
          statusTd,
        );
        return tr;
      }),
    );
    show(el('#a07-recipients-wrap'), res.recipients.length > 0);

    const canSaveRec = res.year !== null && res.month_to !== null;
    const saveRecBox = el<HTMLInputElement>('#a07-save-rec');
    saveRecBox.checked = canSaveRec;
    show(el('#a07-save-rec-wrap'), canSaveRec);
    show(el('#a07-preview'), true);
  }

  el('#a07-mode-live').addEventListener('click', () => setMode('live'));
  el('#a07-mode-file').addEventListener('click', () => setMode('file'));

  el('#a07-file').addEventListener('change', () => {
    if (importing) return;
    const input = el<HTMLInputElement>('#a07-file');
    a07SelectedFile = input.files?.[0] ?? null;
    invalidatePreview();
    show(el('#a07-done'), false);
    setStatus(a07Status, '');
  });

  for (const fieldId of ['#a07-year', '#a07-from', '#a07-to']) {
    el(fieldId).addEventListener('input', () => {
      if (!importing) invalidatePreview();
    });
    el(fieldId).addEventListener('change', () => {
      if (!importing) invalidatePreview();
    });
  }

  el('#a07-preview-live-btn').addEventListener('click', () => {
    if (importing || !deps.mayWrite()) return;
    const year = parseYearInput(el<HTMLInputElement>('#a07-year').value);
    const from = parseMonthInput(el<HTMLInputElement>('#a07-from').value);
    const to = parseMonthInput(el<HTMLInputElement>('#a07-to').value);
    if (year === null || from === null || to === null || from > to) {
      setStatus(
        a07Status,
        t(
          'Oppgi gyldig år (2020–2100) og månedsintervall (1–12, fra må være før eller lik til).',
          'Enter a valid year (2020–2100) and month range (1–12, start month must not exceed end month).',
        ),
      );
      return;
    }
    const ticket = previewSeq.next();
    const btn = el<HTMLButtonElement>('#a07-preview-live-btn');
    btn.disabled = true;
    btn.textContent = 'Henter A07 fra Skatteetaten …';
    setStatus(a07Status, '');
    void importA07FromSkatteetaten(deps.getCompany().id, {
      year,
      month_from: from,
      month_to: to,
      save_reconciliation: false,
      dry_run: true,
    })
      .then((res) => {
        if (!previewSeq.isCurrent(ticket) || a07Mode !== 'live') return;
        a07PreviewPeriod = { year, from, to };
        renderPreview(res);
        setStatus(
          a07Status,
          `Forhåndsvisning klar: ${res.employees_created} nye ansatte og ${res.employments_created} nye arbeidsforhold. Kontroller tallene før du importerer.`,
          'ok',
        );
      })
      .catch((err: unknown) => {
        if (!previewSeq.isCurrent(ticket)) return;
        setStatus(
          a07Status,
          err instanceof ApiError ? err.message : 'Klarte ikke å forhåndsvise A07-importen.',
        );
      })
      .finally(() => {
        if (previewSeq.isCurrent(ticket)) {
          btn.textContent = 'Forhåndsvis import';
          btn.disabled = importing || !deps.getOverview().systembruker_avstemming_klar;
        }
      });
  });

  el('#a07-preview-file-btn').addEventListener('click', () => {
    if (importing || !deps.mayWrite()) return;
    const input = el<HTMLInputElement>('#a07-file');
    const file = input.files?.[0] ?? a07SelectedFile;
    if (!file) {
      setStatus(
        a07Status,
        'Velg en a-melding- eller A07-fil (PDF, JSON eller XML) før du forhåndsviser.',
      );
      return;
    }
    a07SelectedFile = file;
    const ticket = previewSeq.next();
    const btn = el<HTMLButtonElement>('#a07-preview-file-btn');
    btn.disabled = true;
    btn.textContent = 'Leser filen …';
    setStatus(a07Status, '');
    void importA07FromFile(deps.getCompany().id, file, {
      save_reconciliation: false,
      dry_run: true,
    })
      .then((res) => {
        if (!previewSeq.isCurrent(ticket) || a07Mode !== 'file') return;
        renderPreview(res);
        setStatus(
          a07Status,
          res.source === 'pdf'
            ? `Forhåndsvisning klar fra PDF (${formatA07Period(res.year, res.month_from, res.month_to)}). Kontroller tallene før du importerer.`
            : `Forhåndsvisning klar: ${res.employees_created} nye ansatte og ${res.employments_created} nye arbeidsforhold. Kontroller tallene før du importerer.`,
          'ok',
        );
      })
      .catch((err: unknown) => {
        if (!previewSeq.isCurrent(ticket)) return;
        setStatus(
          a07Status,
          err instanceof ApiError ? err.message : 'Klarte ikke å forhåndsvise A07-importen.',
        );
      })
      .finally(() => {
        if (previewSeq.isCurrent(ticket)) {
          btn.textContent = 'Forhåndsvis import';
          btn.disabled = importing;
        }
      });
  });

  el('#a07-reset-btn').addEventListener('click', () => {
    if (importing) return;
    invalidatePreview();
    clearFileInput();
    setStatus(a07Status, '');
  });

  el('#a07-confirm-btn').addEventListener('click', () => {
    if (importing || !a07LastPreview || !deps.mayWrite()) return;
    const btn = el<HTMLButtonElement>('#a07-confirm-btn');
    const resetBtn = el<HTMLButtonElement>('#a07-reset-btn');
    const livePrevBtn = el<HTMLButtonElement>('#a07-preview-live-btn');
    const filePrevBtn = el<HTMLButtonElement>('#a07-preview-file-btn');
    const saveRec = el<HTMLInputElement>('#a07-save-rec').checked;

    let req: Promise<A07ImportResult>;
    if (a07Mode === 'live') {
      const year =
        a07PreviewPeriod?.year ?? parseYearInput(el<HTMLInputElement>('#a07-year').value);
      const from =
        a07PreviewPeriod?.from ?? parseMonthInput(el<HTMLInputElement>('#a07-from').value);
      const to = a07PreviewPeriod?.to ?? parseMonthInput(el<HTMLInputElement>('#a07-to').value);
      if (year === null || from === null || to === null || from > to) {
        setStatus(
          a07Status,
          t(
            'Oppgi gyldig år (2020–2100) og månedsintervall (1–12, fra må være før eller lik til).',
            'Enter a valid year (2020–2100) and month range (1–12, start month must not exceed end month).',
          ),
        );
        return;
      }
      req = importA07FromSkatteetaten(deps.getCompany().id, {
        year,
        month_from: from,
        month_to: to,
        save_reconciliation: saveRec,
        dry_run: false,
      });
    } else {
      const input = el<HTMLInputElement>('#a07-file');
      const file = input.files?.[0] ?? a07SelectedFile;
      if (!file) {
        setStatus(
          a07Status,
          'Velg en a-melding- eller A07-fil (PDF, JSON eller XML) før du forhåndsviser.',
        );
        return;
      }
      req = importA07FromFile(deps.getCompany().id, file, {
        save_reconciliation: saveRec,
        dry_run: false,
      });
    }

    previewSeq.invalidate();
    importing = true;
    btn.disabled = true;
    resetBtn.disabled = true;
    livePrevBtn.disabled = true;
    filePrevBtn.disabled = true;
    btn.textContent = 'Importerer fra A07 …';
    setStatus(a07Status, '');

    void req
      .then((res) => {
        invalidatePreview();
        clearFileInput();
        if (res.reconciliation_id !== null && res.year !== null && res.month_to !== null) {
          el<HTMLInputElement>('#rec-year').value = String(res.year);
          el<HTMLInputElement>('#rec-from').value = String(res.month_from ?? 1);
          el<HTMLInputElement>('#rec-to').value = String(res.month_to);
        }
        const doneMsg =
          res.source === 'pdf'
            ? res.reconciliation_id !== null
              ? 'Import fullført fra PDF: bekreftede måneder og A07-avstemmingsgrunnlaget er lagret.'
              : 'Import fullført fra PDF.'
            : res.reconciliation_id !== null
              ? `Import fullført: ${res.employees_created} nye ansatte, ${res.employments_created} nye arbeidsforhold, og A07-avstemmingsgrunnlaget er lagret.`
              : `Import fullført: ${res.employees_created} nye ansatte, ${res.employments_created} nye arbeidsforhold.`;
        el('#a07-done-summary').textContent = doneMsg;
        show(el('#a07-done'), true);
        setStatus(a07Status, doneMsg, 'ok');
        void deps.onImported().catch(() => undefined);
      })
      .catch((err: unknown) => {
        setStatus(
          a07Status,
          err instanceof ApiError ? err.message : 'Klarte ikke å gjennomføre A07-importen.',
        );
      })
      .finally(() => {
        importing = false;
        btn.textContent = 'Importer fra A07';
        btn.disabled = false;
        resetBtn.disabled = false;
        livePrevBtn.disabled = !deps.getOverview().systembruker_avstemming_klar;
        filePrevBtn.disabled = false;
      });
  });

  return { renderAccess, scrubSensitiveInputs };
}
