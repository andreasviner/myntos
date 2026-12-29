/**
 * Submitted A-melding list, A03 status polling, and "filed elsewhere" marking
 * (`#innsendinger`) extracted from `/amelding/`.
 */

import {
  ameldingA03ToAutoPoll,
  ameldingStatusMeta,
  defaultElsewhereFiledDate,
  formatAccountNumber,
  isAmeldingA03Resolved,
} from '../amelding';
import { normaliseAmount, parseDecimalToOreBigInt, parseOreBigInt } from '../amount';
import {
  ApiError,
  fetchAmeldingSubmissionXml,
  pollAmeldingA03,
  recordAmeldingFiledElsewhere,
  type AmeldingOverview,
  type AmeldingSubmission,
  type Company,
} from '../api';
import { el, setStatus, show, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import { isoDate, kroner, osloToday } from '../format';
import { t } from '../i18n';
import { formatPeriodLabel, formatPeriodLabelEn } from '../lonn';
import { isIsoDateString, parseMonthInput, parseYearInput } from '../lonn_page/form_validation';
import { createStatusPoller } from '../polling';
import { createWithdrawElsewhereDialog } from './withdraw_dialog';

export interface SubmissionsDeps {
  getCompany: () => Company;
  getOverview: () => AmeldingOverview;
  mayWrite: () => boolean;
  onChanged: () => Promise<void>;
}

export interface SubmissionsController {
  render(subs: AmeldingSubmission[]): void;
  stopPolling(): void;
  startPolling(sub: AmeldingSubmission, initialDelayMs?: number): void;
  maybeAutoPoll(activeYear: number, activeMonth: number): void;
  syncElsewhereFiledDateDefault(): void;
  scrubSensitiveInputs(): void;
}

export function mountAmeldingSubmissions(deps: SubmissionsDeps): SubmissionsController {
  const subsStatus = el<HTMLParagraphElement>('#subs-status');
  const subsPollStatus = el<HTMLParagraphElement>('#subs-poll-status');
  const withdrawDialog = createWithdrawElsewhereDialog();
  const a03Poller = createStatusPoller();
  const autoPolledA03Ids = new Set<number>();
  let submittingElsewhere = false;

  function stopPolling(): void {
    a03Poller.stop();
    subsPollStatus.textContent = '';
    show(subsPollStatus, false);
  }

  function startPolling(sub: AmeldingSubmission, initialDelayMs = 3500): void {
    autoPolledA03Ids.add(sub.id);
    subsPollStatus.textContent = `Henter A03-tilbakemelding for ${sub.period} fra Skatteetaten …`;
    show(subsPollStatus, true);
    a03Poller.start({
      poll: () => pollAmeldingA03(deps.getCompany().id, sub.id),
      isDone: (updated) => isAmeldingA03Resolved(updated),
      initialDelayMs,
      intervalMs: 3500,
      maxAttempts: 9,
      onDone: async (updated) => {
        subsPollStatus.textContent = '';
        show(subsPollStatus, false);
        setStatus(
          subsStatus,
          updated.status === 'avvist'
            ? `A-melding for ${updated.period} ble avvist av Skatteetaten. Se tilbakemeldingen under.`
            : `Hentet A03-tilbakemelding for ${updated.period}.`,
          updated.status === 'avvist' ? undefined : 'ok',
        );
        await deps.onChanged().catch(() => undefined);
      },
      onTimeout: () => {
        subsPollStatus.textContent =
          `A03-tilbakemeldingen for ${sub.period} er ikke klar ennå. Bruk «Oppdater status (A03)» igjen om litt.`;
        show(subsPollStatus, true);
      },
      onError: () => {
        subsPollStatus.textContent = '';
        show(subsPollStatus, false);
      },
    });
  }

  function maybeAutoPoll(activeYear: number, activeMonth: number): void {
    const overview = deps.getOverview();
    const pending = ameldingA03ToAutoPoll(
      overview.submissions,
      activeYear,
      activeMonth,
      overview.systembruker_amelding_klar,
      deps.mayWrite(),
    );
    if (pending !== null && !autoPolledA03Ids.has(pending.id)) {
      startPolling(pending, 1500);
    }
  }

  function syncElsewhereFiledDateDefault(): void {
    const y = parseYearInput(el<HTMLInputElement>('#ew-year').value);
    const m = parseMonthInput(el<HTMLSelectElement>('#ew-month').value);
    if (y === null || m === null) return;
    el<HTMLInputElement>('#ew-filed-on').value = defaultElsewhereFiledDate(y, m, osloToday());
  }

  function clearElsewhereInputs(): void {
    el<HTMLInputElement>('#ew-note').value = '';
    el<HTMLInputElement>('#ew-gross').value = '';
    el<HTMLInputElement>('#ew-tax').value = '';
    el<HTMLInputElement>('#ew-aga').value = '';
  }

  function scrubSensitiveInputs(): void {
    clearElsewhereInputs();
    show(el('#elsewhere-form'), false);
  }

  function render(subs: AmeldingSubmission[]): void {
    const writable = deps.mayWrite();
    const company = deps.getCompany();
    const overview = deps.getOverview();
    show(el('#elsewhere-toggle-btn'), writable);
    if (!writable) show(el('#elsewhere-form'), false);
    const list = el('#subs-list');
    list.replaceChildren(
      ...subs.map((sub) => {
        const card = document.createElement('article');
        card.className = 'sub-card';
        const isElsewhere = sub.status === 'annet_program';

        const head = document.createElement('div');
        head.className = 'sub-head';
        const title = document.createElement('strong');
        title.textContent =
          `${formatPeriodLabel(sub.year, sub.month)}` +
          (sub.is_replacement ? ' (erstatningsmelding)' : '');
        const badge = document.createElement('span');
        const st = ameldingStatusMeta(sub.status, sub.filed_elsewhere_source);
        badge.className = 'badge';
        badge.dataset.tone = st.tone;
        badge.textContent = st.label;
        head.append(title, badge);
        card.append(head);

        const meta = document.createElement('p');
        meta.className = 'sub-meta';
        meta.textContent =
          `Brutto: ${kroner(sub.total_gross)} · Forskuddstrekk: ${kroner(sub.total_forskuddstrekk)} · ` +
          `AGA: ${kroner(sub.total_aga)} · Ansatte: ${sub.employee_count}` +
          (sub.forsendelses_id ? ` · Forsendelse: ${sub.forsendelses_id}` : '');
        card.append(meta);

        if (isElsewhere) {
          const info = document.createElement('p');
          info.className = 'sub-meta';
          if (sub.filed_elsewhere_source === 'a07') {
            info.textContent = sub.filed_elsewhere_on
              ? `Bekreftet levert hos Skatteetaten via A07 (frist/dato ${isoDate(sub.filed_elsewhere_on)}).`
              : 'Bekreftet levert hos Skatteetaten via A07.';
          } else {
            info.textContent = sub.filed_elsewhere_on
              ? `Registrert som sendt fra et annet program ${isoDate(sub.filed_elsewhere_on)}.`
              : 'Registrert som sendt fra et annet program.';
          }
          card.append(info);
          if (sub.filed_elsewhere_note) {
            const noteP = document.createElement('p');
            noteP.className = 'sub-meta';
            noteP.setAttribute('data-no-translate', '');
            noteP.textContent = sub.filed_elsewhere_note;
            card.append(noteP);
          }
        } else {
          const pay = document.createElement('div');
          pay.className = 'pay-grid';
          const p1 = document.createElement('div');
          p1.textContent = `Kontonummer Skatteetaten: ${formatAccountNumber(sub.betaling_kontonummer ?? overview.skatteetaten_payment_account)}`;
          const p2 = document.createElement('div');
          p2.textContent =
            `Forskuddstrekk KID: ${sub.forskuddstrekk_kid ?? 'Venter på A03'}` +
            (sub.forskuddstrekk_forfall ? ` (forfall ${isoDate(sub.forskuddstrekk_forfall)})` : '');
          const p3 = document.createElement('div');
          p3.textContent =
            `AGA KID: ${sub.aga_kid ?? 'Venter på A03'}` +
            (sub.aga_forfall ? ` (forfall ${isoDate(sub.aga_forfall)})` : '');
          pay.append(p1, p2, p3);
          card.append(pay);
        }

        const a03List = Array.isArray(sub.a03_messages)
          ? sub.a03_messages.filter(
              (m): m is { alvorlighetsgrad?: string; kode?: string; beskrivelse?: string } =>
                Boolean(m && typeof m === 'object' && (m.beskrivelse || m.kode)),
            )
          : [];
        if (a03List.length > 0) {
          const ul = document.createElement('ul');
          ul.className = `a03-messages${sub.status === 'avvist' ? ' is-rejected' : ''}`;
          for (const item of a03List) {
            const li = document.createElement('li');
            li.setAttribute('data-no-translate', '');
            const parts = [item.kode, item.alvorlighetsgrad].filter(Boolean).join(' · ');
            li.textContent = parts
              ? `${parts}: ${item.beskrivelse ?? ''}`
              : (item.beskrivelse ?? '');
            ul.append(li);
          }
          card.append(ul);
        } else if (sub.error_message) {
          const errP = document.createElement('p');
          errP.className = 'sub-meta diff-bad';
          errP.textContent = sub.error_message;
          card.append(errP);
        }

        const actions = document.createElement('div');
        actions.className = 'form-actions';
        if (writable && sub.status !== 'opphevet' && sub.status !== 'avvist') {
          const periodLabelNb = formatPeriodLabel(sub.year, sub.month);
          const periodLabelEn = formatPeriodLabelEn(sub.year, sub.month);
          if (parseOreBigInt(sub.total_forskuddstrekk) > 0n) {
            const taxLink = document.createElement('a');
            taxLink.className = 'btn btn-soft btn-small';
            const taxText = sub.forskuddstrekk_kid
              ? t(
                  `Forskuddstrekk ${periodLabelNb} (KID ${sub.forskuddstrekk_kid})`,
                  `Withholding tax ${periodLabelEn} (KID ${sub.forskuddstrekk_kid})`,
                )
              : t(`Forskuddstrekk ${periodLabelNb}`, `Withholding tax ${periodLabelEn}`);
            const taxParams = new URLSearchParams({
              type: 'forskuddstrekk',
              belop: sub.total_forskuddstrekk,
              tekst: taxText,
              part: 'Skatteetaten',
            });
            if (sub.forskuddstrekk_forfall) taxParams.set('dato', sub.forskuddstrekk_forfall);
            taxLink.href = `/kontantstrom/?${taxParams.toString()}`;
            taxLink.textContent = 'Før forskuddstrekk';
            actions.append(taxLink);
          }
          if (parseOreBigInt(sub.total_aga) > 0n) {
            const agaLink = document.createElement('a');
            agaLink.className = 'btn btn-soft btn-small';
            const agaText = sub.aga_kid
              ? t(
                  `Arbeidsgiveravgift ${periodLabelNb} (KID ${sub.aga_kid})`,
                  `Employer's NIC (AGA) ${periodLabelEn} (KID ${sub.aga_kid})`,
                )
              : t(`Arbeidsgiveravgift ${periodLabelNb}`, `Employer's NIC (AGA) ${periodLabelEn}`);
            const agaParams = new URLSearchParams({
              type: 'arbeidsgiveravgift_oppgjor',
              belop: sub.total_aga,
              tekst: agaText,
              part: 'Skatteetaten',
            });
            if (sub.aga_forfall) agaParams.set('dato', sub.aga_forfall);
            agaLink.href = `/kontantstrom/?${agaParams.toString()}`;
            agaLink.textContent = 'Før arbeidsgiveravgift';
            actions.append(agaLink);
          }
        }
        if (writable && isElsewhere) {
          const undoBtn = document.createElement('button');
          undoBtn.type = 'button';
          undoBtn.className = 'btn btn-ghost btn-small';
          undoBtn.textContent = 'Angre merking';
          undoBtn.addEventListener('click', () => {
            if (!deps.mayWrite()) return;
            setStatus(subsStatus, '');
            withdrawDialog.open(company.id, sub, async () => {
              setStatus(subsStatus, `Angret merking for ${sub.period}.`, 'ok');
              await deps.onChanged().catch(() => undefined);
            });
          });
          actions.append(undoBtn);
        } else {
          if (writable && sub.forsendelses_id && overview.systembruker_amelding_klar) {
            const pollBtn = document.createElement('button');
            pollBtn.type = 'button';
            pollBtn.className = 'btn btn-ghost btn-small';
            pollBtn.textContent = 'Oppdater status (A03)';
            let polling = false;
            pollBtn.addEventListener('click', () => {
              if (polling || !deps.mayWrite()) return;
              stopPolling();
              polling = true;
              pollBtn.disabled = true;
              setStatus(subsStatus, '');
              void pollAmeldingA03(company.id, sub.id)
                .then(() => {
                  setStatus(subsStatus, `Hentet A03-tilbakemelding for ${sub.period}.`, 'ok');
                  return deps.onChanged().catch(() => undefined);
                })
                .catch((err: unknown) => {
                  setStatus(
                    subsStatus,
                    err instanceof ApiError
                      ? err.message
                      : 'Klarte ikke å hente A03 fra Skatteetaten.',
                  );
                })
                .finally(() => {
                  polling = false;
                  pollBtn.disabled = false;
                });
            });
            actions.append(pollBtn);
          }
          if (writable && sub.status !== 'opphevet') {
            const xmlBtn = document.createElement('button');
            xmlBtn.type = 'button';
            xmlBtn.className = 'btn btn-ghost btn-small';
            xmlBtn.textContent = 'A02 XML';
            let downloading = false;
            xmlBtn.addEventListener('click', () => {
              if (downloading || !deps.mayWrite()) return;
              downloading = true;
              xmlBtn.disabled = true;
              xmlBtn.setAttribute('aria-busy', 'true');
              setStatus(subsStatus, '');
              const filename = sanitizeDownloadFilename(
                `amelding-${sub.year}-${String(sub.month).padStart(2, '0')}-${sub.id}.xml`,
                `amelding-${sub.id}.xml`,
              );
              void fetchAmeldingSubmissionXml(company.id, sub.id)
                .then((blob) => triggerBlobDownload(blob, filename, 4000))
                .catch((err: unknown) => {
                  setStatus(
                    subsStatus,
                    err instanceof ApiError
                      ? err.message
                      : t('Klarte ikke å laste ned A02 XML.', 'Could not download A02 XML.'),
                  );
                })
                .finally(() => {
                  downloading = false;
                  xmlBtn.disabled = false;
                  xmlBtn.removeAttribute('aria-busy');
                });
            });
            actions.append(xmlBtn);
          }
        }
        if (actions.childNodes.length > 0) card.append(actions);

        return card;
      }),
    );
    show(el('#subs-empty'), subs.length === 0);
  }

  el('#elsewhere-toggle-btn').addEventListener('click', () => {
    const form = el('#elsewhere-form');
    const willOpen = form.hidden;
    show(form, willOpen);
    if (willOpen) {
      setStatus(subsStatus, '');
      syncElsewhereFiledDateDefault();
    }
  });

  el('#ew-cancel-btn').addEventListener('click', () => {
    clearElsewhereInputs();
    show(el('#elsewhere-form'), false);
    setStatus(subsStatus, '');
  });

  el('#ew-year').addEventListener('change', syncElsewhereFiledDateDefault);
  el('#ew-month').addEventListener('change', syncElsewhereFiledDateDefault);

  el('#elsewhere-form').addEventListener('submit', (event) => {
    event.preventDefault();
    if (submittingElsewhere || !deps.mayWrite()) return;
    const btn = el<HTMLButtonElement>('#ew-submit-btn');
    const year = parseYearInput(el<HTMLInputElement>('#ew-year').value);
    const month = parseMonthInput(el<HTMLSelectElement>('#ew-month').value);
    const filedOn = el<HTMLInputElement>('#ew-filed-on').value.trim();
    const note = el<HTMLInputElement>('#ew-note').value.trim();
    const grossRaw = el<HTMLInputElement>('#ew-gross').value.trim();
    const taxRaw = el<HTMLInputElement>('#ew-tax').value.trim();
    const agaRaw = el<HTMLInputElement>('#ew-aga').value.trim();
    if (year === null || month === null) {
      setStatus(
        subsStatus,
        t(
          'Oppgi gyldig år (2020–2100) og måned (1–12).',
          'Enter a valid year (2020–2100) and month (1–12).',
        ),
      );
      return;
    }
    if (!filedOn || !isIsoDateString(filedOn)) {
      setStatus(subsStatus, 'Oppgi innsendingsdato før du lagrer merkingen.');
      return;
    }
    const grossVal = grossRaw ? normaliseAmount(grossRaw) : null;
    const taxVal = taxRaw ? normaliseAmount(taxRaw) : null;
    const agaVal = agaRaw ? normaliseAmount(agaRaw) : null;
    if (
      (grossRaw && grossVal === null) ||
      (taxRaw && taxVal === null) ||
      (agaRaw && agaVal === null)
    ) {
      setStatus(
        subsStatus,
        t(
          'Ett av beløpene kunne ikke leses. Bruk tall, for eksempel 15000 eller 15000,50.',
          'One of the amounts could not be parsed. Use numbers, for example 15000 or 15000.50.',
        ),
      );
      return;
    }
    const grossOre = grossVal === null ? null : parseDecimalToOreBigInt(grossVal);
    const taxOre = taxVal === null ? null : parseDecimalToOreBigInt(taxVal);
    const agaOre = agaVal === null ? null : parseDecimalToOreBigInt(agaVal);
    if (
      (grossVal !== null && (grossVal.startsWith('-') || grossOre === null || grossOre < 0n)) ||
      (taxVal !== null && (taxVal.startsWith('-') || taxOre === null || taxOre < 0n)) ||
      (agaVal !== null && (agaVal.startsWith('-') || agaOre === null || agaOre < 0n))
    ) {
      setStatus(
        subsStatus,
        t(
          'Beløp må oppgis som positive tall (0 eller høyere), også for forskuddstrekk.',
          'Amounts must be non-negative numbers (0 or higher), including withholding tax.',
        ),
      );
      return;
    }
    submittingElsewhere = true;
    btn.disabled = true;
    setStatus(subsStatus, '');
    void recordAmeldingFiledElsewhere(deps.getCompany().id, {
      year,
      month,
      filed_on: filedOn,
      total_gross: grossVal,
      total_forskuddstrekk: taxVal,
      total_aga: agaVal,
      note: note || null,
    })
      .then((sub) => {
        clearElsewhereInputs();
        show(el('#elsewhere-form'), false);
        setStatus(
          subsStatus,
          `Merket a-melding for ${sub.period} som sendt fra et annet program.`,
          'ok',
        );
        return deps.onChanged().catch(() => undefined);
      })
      .catch((err: unknown) => {
        setStatus(
          subsStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre merkingen.',
        );
      })
      .finally(() => {
        submittingElsewhere = false;
        btn.disabled = false;
      });
  });

  return {
    render,
    stopPolling,
    startPolling,
    maybeAutoPoll,
    syncElsewhereFiledDateDefault,
    scrubSensitiveInputs,
  };
}
