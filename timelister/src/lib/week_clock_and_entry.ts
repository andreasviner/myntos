/**
 * Live stopwatch (`Live stempling`), detailed quick-entry form, and CSV export
 * controller extracted from `timelister/src/pages/index.astro`.
 */

import { api, type Company, type EntryKind, type SelfActiveClock } from './api';
import { refreshAfterWrite } from './async_guards';
import {
  computeRangeSeconds,
  fmtDurationClock,
  formatDuration,
  parseDurationInput,
  resolveDurationSeconds,
  safeFilenameSegment,
} from './format';
import { t } from './i18n';

export interface WeekClockAndEntryOptions {
  getCompany: () => Company | null;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onRefreshWeek: () => Promise<void>;
  onSelectWorkedDate: (iso: string) => void;
}

export interface WeekClockAndEntryController {
  renderClock: () => void;
  refreshClock: () => Promise<void>;
  updateRangePreview: () => void;
  wireEvents: () => void;
}

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

export function createWeekClockAndEntryController(
  opts: WeekClockAndEntryOptions,
): WeekClockAndEntryController {
  let activeClock: SelfActiveClock | null = null;
  let clockFetchedAt = Date.now();
  let clockTimer: number | null = null;

  function renderClock(): void {
    const display = $('clock-display');
    const meta = $('clock-meta');
    const startCtrl = $('clock-start-controls');
    const runCtrl = $('clock-running-controls');
    const pauseBtn = $('btn-clock-pause');
    const resumeBtn = $('btn-clock-resume');

    if (clockTimer !== null) {
      window.clearInterval(clockTimer);
      clockTimer = null;
    }

    if (!activeClock) {
      display.textContent = '00:00:00';
      meta.textContent = t(
        'Velg prosjekt og trykk Start for å stemple inn.',
        'Select a project and press Start to clock in.',
      );
      startCtrl.hidden = false;
      runCtrl.hidden = true;
      return;
    }

    startCtrl.hidden = true;
    runCtrl.hidden = false;
    pauseBtn.hidden = activeClock.is_paused;
    resumeBtn.hidden = !activeClock.is_paused;

    const projSpan = document.createElement('span');
    projSpan.setAttribute('data-no-translate', '');
    projSpan.textContent = `${activeClock.project_code} ${activeClock.project_name} · ${activeClock.activity}`;
    if (activeClock.is_paused) {
      meta.replaceChildren(projSpan, document.createTextNode(t(' (på pause)', ' (paused)')));
    } else {
      meta.replaceChildren(projSpan);
    }

    const updateTick = () => {
      if (!activeClock) return;
      const extra = activeClock.is_paused ? 0 : Math.floor((Date.now() - clockFetchedAt) / 1000);
      display.textContent = fmtDurationClock(activeClock.elapsed_seconds + extra);
    };
    updateTick();
    if (!activeClock.is_paused) {
      clockTimer = window.setInterval(updateTick, 1000);
    }
  }

  async function refreshClock(): Promise<void> {
    const company = opts.getCompany();
    if (!company) return;
    const res = await api.getMyClock(company.id);
    activeClock = res.clock;
    clockFetchedAt = Date.now();
    renderClock();
  }

  function updateRangePreview(): void {
    const s = $<HTMLInputElement>('qe-start').value;
    const e = $<HTMLInputElement>('qe-end').value;
    const brk = Number($<HTMLInputElement>('qe-break').value || '0');
    const preview = $('qe-preview');
    if (s && e) {
      const sec = computeRangeSeconds(s, e, brk);
      preview.textContent =
        sec !== null
          ? `${t('Beregnet', 'Calculated')}: ${formatDuration(sec)}`
          : t('Slutt må være etter start', 'End time must be after start time');
    } else {
      preview.textContent = '';
    }
  }

  function wireEvents(): void {
    $('qe-start').addEventListener('input', updateRangePreview);
    $('qe-end').addEventListener('input', updateRangePreview);
    $('qe-break').addEventListener('input', updateRangePreview);

    $('btn-clock-start').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      const projectId = Number($<HTMLSelectElement>('clock-project').value);
      if (!projectId) {
        opts.onShowBanner(t('Velg et prosjekt først.', 'Select a project first.'), 'err');
        return;
      }
      const activity = $<HTMLInputElement>('clock-activity').value.trim() || t('Arbeid', 'Work');
      const kind = $<HTMLSelectElement>('clock-kind').value as EntryKind;
      const btn = $<HTMLButtonElement>('btn-clock-start');
      const idle = btn.textContent ?? '';
      btn.disabled = true;
      btn.textContent = t('Starter …', 'Starting …');
      try {
        activeClock = await api.startMyClock(company.id, {
          project_id: projectId,
          activity,
          entry_kind: kind,
        });
        clockFetchedAt = Date.now();
        renderClock();
        opts.onShowBanner(t('Stempling startet.', 'Timer started.'));
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke starte stempling.', 'Could not start timer.'),
          'err',
        );
      } finally {
        btn.disabled = false;
        btn.textContent = idle;
      }
    });

    $('btn-clock-pause').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      try {
        activeClock = await api.pauseMyClock(company.id);
        clockFetchedAt = Date.now();
        renderClock();
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error ? err.message : t('Kunne ikke pause.', 'Could not pause timer.'),
          'err',
        );
      }
    });

    $('btn-clock-resume').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      try {
        activeClock = await api.resumeMyClock(company.id);
        clockFetchedAt = Date.now();
        renderClock();
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke gjenoppta.', 'Could not resume timer.'),
          'err',
        );
      }
    });

    $('btn-clock-stop').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      const brk = Math.max(0, Number($<HTMLInputElement>('clock-stop-break').value || '0'));
      const btn = $<HTMLButtonElement>('btn-clock-stop');
      const idle = btn.textContent ?? '';
      btn.disabled = true;
      btn.textContent = t('Lagrer …', 'Saving …');
      try {
        const entry = await api.stopMyClock(company.id, { break_minutes: brk });
        activeClock = null;
        renderClock();
        const entryDurNb = formatDuration(
          resolveDurationSeconds(entry.duration_seconds, entry.hours),
          'nb',
        );
        const entryDurEn = formatDuration(
          resolveDurationSeconds(entry.duration_seconds, entry.hours),
          'en',
        );
        const stopMsg = t(
          `Stempling lagret: ${entryDurNb} på ${entry.project_name}.`,
          `Timer saved: ${entryDurEn} on ${entry.project_name}.`,
        );
        opts.onShowBanner(stopMsg);
        await refreshAfterWrite(opts.onRefreshWeek, opts.onShowBanner, stopMsg);
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke stoppe stempling.', 'Could not stop timer.'),
          'err',
        );
      } finally {
        btn.disabled = false;
        btn.textContent = idle;
      }
    });

    $('quick-entry-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const company = opts.getCompany();
      if (!company) return;
      const project_id = Number($<HTMLSelectElement>('qe-project').value);
      const dateInput = $<HTMLInputElement>('qe-date');
      const worked_on = dateInput.value;
      if (!worked_on) {
        dateInput.focus();
        opts.onShowBanner(t('Velg en dato.', 'Choose a date.'), 'err');
        return;
      }
      const activity = $<HTMLInputElement>('qe-activity').value.trim() || t('Arbeid', 'Work');
      const entry_kind = $<HTMLSelectElement>('qe-kind').value as EntryKind;
      const hoursInput = $<HTMLInputElement>('qe-hours');
      const rawHours = hoursInput.value.trim();
      const startTime = $<HTMLInputElement>('qe-start').value;
      const endTime = $<HTMLInputElement>('qe-end').value;
      const breakInput = $<HTMLInputElement>('qe-break');
      const rawBreak = breakInput.value.trim();
      const break_minutes = rawBreak === '' ? 0 : Number(rawBreak);
      if (!Number.isInteger(break_minutes) || break_minutes < 0 || break_minutes > 480) {
        breakInput.focus();
        opts.onShowBanner(
          t(
            'Pause må være et helt tall mellom 0 og 480 minutter.',
            'Break must be a whole number between 0 and 480 minutes.',
          ),
          'err',
        );
        return;
      }
      const description = $<HTMLInputElement>('qe-desc').value.trim();
      const billable = $<HTMLInputElement>('qe-billable').checked;

      let hours: string | null = null;
      let duration_minutes: number | null = null;
      let started_at: string | null = null;
      let ended_at: string | null = null;

      if (rawHours) {
        const parsed = parseDurationInput(rawHours, { allowZero: false });
        if (!parsed.ok || parsed.kind === 'zero') {
          hoursInput.focus();
          const msg =
            !parsed.ok && parsed.reason === 'minutes_range'
              ? t(
                  'Minutter i varighet (TT:MM) må være mellom 00 og 59.',
                  'Minutes in duration (HH:MM) must be between 00 and 59.',
                )
              : t(
                  'Oppgi gyldig varighet som desimaltimer eller TT:MM (f.eks. 7,5 eller 1:20).',
                  'Enter a valid duration as decimal hours or HH:MM (e.g. 7.5 or 1:20).',
                );
          opts.onShowBanner(msg, 'err');
          return;
        }
        if (parsed.kind === 'hhmm') {
          duration_minutes = parsed.durationMinutes;
        } else {
          hours = parsed.hours;
        }
      } else if (startTime && endTime) {
        started_at = `${worked_on}T${startTime}:00`;
        ended_at = `${worked_on}T${endTime}:00`;
      } else {
        opts.onShowBanner(
          t(
            'Oppgi enten antall timer eller både fra- og til-klokkeslett.',
            'Enter either a number of hours or both start and end times.',
          ),
          'err',
        );
        return;
      }

      const submitBtn = $<HTMLButtonElement>('btn-qe-submit');
      const idleLabel = submitBtn.textContent ?? '';
      submitBtn.disabled = true;
      submitBtn.textContent = t('Lagrer …', 'Saving …');
      try {
        await api.createMyEntry(company.id, {
          project_id,
          worked_on,
          ...(duration_minutes !== null
            ? { duration_minutes }
            : hours !== null
              ? { hours }
              : { started_at, ended_at }),
          break_minutes,
          activity,
          description,
          billable,
          entry_kind,
        });
        $<HTMLInputElement>('qe-hours').value = '';
        $<HTMLInputElement>('qe-desc').value = '';
        const savedMsg = t('Timeregistrering lagret.', 'Time entry saved.');
        opts.onShowBanner(savedMsg);
        opts.onSelectWorkedDate(worked_on);
        await refreshAfterWrite(opts.onRefreshWeek, opts.onShowBanner, savedMsg);
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke lagre registreringen.', 'Could not save the entry.'),
          'err',
        );
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = idleLabel;
      }
    });

    $('btn-export-csv').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      const fra = $<HTMLInputElement>('sum-from').value;
      const til = $<HTMLInputElement>('sum-to').value;
      try {
        const blob = await api.downloadMySummaryCsv(company.id, fra, til);
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${t('mine-timer', 'my-hours')}-${safeFilenameSegment(fra, 'fra')}-${safeFilenameSegment(til, 'til')}.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (err) {
        opts.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke eksportere CSV.', 'Could not export CSV.'),
          'err',
        );
      }
    });
  }

  return { renderClock, refreshClock, updateRangePreview, wireEvents };
}
