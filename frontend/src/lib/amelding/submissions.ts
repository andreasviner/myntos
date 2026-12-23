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
import { normaliseAmount } from '../amount';
import {
  ApiError,
  ameldingSubmissionXmlUrl,
  pollAmeldingA03,
  recordAmeldingFiledElsewhere,
  withdrawAmeldingFiledElsewhere,
  type AmeldingOverview,
  type AmeldingSubmission,
  type Company,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, osloToday } from '../format';
import { t } from '../i18n';
import { formatPeriodLabel, formatPeriodLabelEn } from '../lonn';
import { isIsoDateString, parseMonthInput, parseYearInput } from '../lonn_page/form_validation';
import { createStatusPoller } from '../polling';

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
}

export function mountAmeldingSubmissions(deps: SubmissionsDeps): SubmissionsController {
  const subsStatus = el<HTMLParagraphElement>('#subs-status');
  const subsPollStatus = el<HTMLParagraphElement>('#subs-poll-status');
  const a03Poller = createStatusPoller();
  const autoPolledA03Ids = new Set<number>();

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
    const y = Number(el<HTMLInputElement>('#ew-year').value);
    const m = Number(el<HTMLSelectElement>('#ew-month').value);
    if (!Number.isInteger(y) || !Number.isInteger(m) || m < 1 || m > 12) return;
    el<HTMLInputElement>('#ew-filed-on').value = defaultElsewhereFiledDate(y, m, osloToday());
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
          if (Number(sub.total_forskuddstrekk) > 0) {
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
          if (Number(sub.total_aga) > 0) {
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
            undoBtn.disabled = true;
            setStatus(subsStatus, '');
            void withdrawAmeldingFiledElsewhere(company.id, sub.id)
              .then(() => {
                setStatus(subsStatus, `Angret merking for ${sub.period}.`, 'ok');
                return deps.onChanged().catch(() => undefined);
              })
              .catch((err: unknown) => {
                setStatus(
                  subsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å angre merkingen.',
                );
              })
              .finally(() => {
                undoBtn.disabled = false;
              });
          });
          actions.append(undoBtn);
        } else {
          if (writable && sub.forsendelses_id && overview.systembruker_amelding_klar) {
            const pollBtn = document.createElement('button');
            pollBtn.type = 'button';
            pollBtn.className = 'btn btn-ghost btn-small';
            pollBtn.textContent = 'Oppdater status (A03)';
            pollBtn.addEventListener('click', () => {
              stopPolling();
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
                  pollBtn.disabled = false;
                });
            });
            actions.append(pollBtn);
          }
          if (writable && sub.status !== 'opphevet') {
            const xmlLink = document.createElement('a');
            xmlLink.className = 'btn btn-ghost btn-small';
            xmlLink.href = ameldingSubmissionXmlUrl(company.id, sub.id);
            xmlLink.textContent = 'A02 XML';
            actions.append(xmlLink);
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
    show(el('#elsewhere-form'), false);
    setStatus(subsStatus, '');
  });

  el('#ew-year').addEventListener('change', syncElsewhereFiledDateDefault);
  el('#ew-month').addEventListener('change', syncElsewhereFiledDateDefault);

  el('#elsewhere-form').addEventListener('submit', (event) => {
    event.preventDefault();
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
    if (
      (grossVal !== null && Number(grossVal) < 0) ||
      (taxVal !== null && Number(taxVal) < 0) ||
      (agaVal !== null && Number(agaVal) < 0)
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
        el<HTMLInputElement>('#ew-note').value = '';
        el<HTMLInputElement>('#ew-gross').value = '';
        el<HTMLInputElement>('#ew-tax').value = '';
        el<HTMLInputElement>('#ew-aga').value = '';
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
        btn.disabled = false;
      });
  });

  return {
    render,
    stopPolling,
    startPolling,
    maybeAutoPoll,
    syncElsewhereFiledDateDefault,
  };
}
