/**
 * Live stopwatch (`Live stempling`), detailed quick-entry form, and CSV export
 * controller extracted from `timelister/src/pages/index.astro`.
 */

import { api, errorMessage, type Company, type EntryKind, type SelfActiveClock } from './api';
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
import { canInCompany } from './session';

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
  let clockBusy = false;

  function parseBreakMinutes(input: HTMLInputElement): number | null {
    const raw = input.value.trim();
    if (raw === '') return 0;
    const value = Number(raw);
    if (!Number.isInteger(value) || value < 0 || value > 480) {
      return null;
    }
    return value;
  }

  function syncIdleActionLabels(): void {
    const startBtn = document.getElementById('btn-clock-start') as HTMLButtonElement | null;
    if (startBtn && !clockBusy) startBtn.textContent = t('▶ Start', '▶ Start');
    const stopBtn = document.getElementById('btn-clock-stop') as HTMLButtonElement | null;
    if (stopBtn && !clockBusy) stopBtn.textContent = t('⏹ Stopp og lagre', '⏹ Stop & save');
    const qeBtn = document.getElementById('btn-qe-submit') as HTMLButtonElement | null;
    if (qeBtn && !qeBtn.disabled) {
      qeBtn.textContent = t('Lagre timeregistrering', 'Save time entry');
    }
  }

  function stopClockTimer(): void {
    if (clockTimer !== null) {
      window.clearInterval(clockTimer);
      clockTimer = null;
    }
  }

  function updateClockDisplayTick(): void {
    if (!activeClock) return;
    const extra = activeClock.is_paused
      ? 0
      : Math.max(0, Math.floor((Date.now() - clockFetchedAt) / 1000));
    $('clock-display').textContent = fmtDurationClock(activeClock.elapsed_seconds + extra);
  }

  function setClockControlsBusy(busy: boolean): void {
    clockBusy = busy;
    for (const id of ['btn-clock-start', 'btn-clock-pause', 'btn-clock-resume', 'btn-clock-stop']) {
      const el = document.getElementById(id) as HTMLButtonElement | null;
      if (el) el.disabled = busy;
    }
  }

  function renderClock(): void {
    const display = $('clock-display');
    const meta = $('clock-meta');
    const startCtrl = $('clock-start-controls');
    const runCtrl = $('clock-running-controls');
    const pauseBtn = $('btn-clock-pause');
    const resumeBtn = $('btn-clock-resume');

    stopClockTimer();
    syncIdleActionLabels();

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

    updateClockDisplayTick();
    if (!activeClock.is_paused) {
      clockTimer = window.setInterval(updateClockDisplayTick, 1000);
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
    const brk = parseBreakMinutes($<HTMLInputElement>('qe-break'));
    const preview = $('qe-preview');
    if (s && e) {
      if (brk === null) {
        preview.textContent = t(
          'Pause må være et helt tall mellom 0 og 480 minutter.',
          'Break must be a whole number between 0 and 480 minutes.',
        );
        return;
      }
      const grossSec = computeRangeSeconds(s, e, 0);
      if (grossSec === null) {
        preview.textContent = t('Slutt må være etter start', 'End time must be after start time');
        return;
      }
      const sec = computeRangeSeconds(s, e, brk);
      preview.textContent =
        sec !== null
          ? `${t('Beregnet', 'Calculated')}: ${formatDuration(sec)}`
          : t('Pausen må være kortere enn arbeidstiden.', 'Break must be shorter than the work duration.');
    } else {
      preview.textContent = '';
    }
  }

  function wireEvents(): void {
    if (typeof window.addEventListener === 'function') {
      window.addEventListener('pagehide', stopClockTimer);
    }
    if (typeof document.addEventListener === 'function') {
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden && activeClock && !activeClock.is_paused) {
          updateClockDisplayTick();
        }
      });
    }

    $('qe-start').addEventListener('input', updateRangePreview);
    $('qe-end').addEventListener('input', updateRangePreview);
    $('qe-break').addEventListener('input', updateRangePreview);

    $('btn-clock-start').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company || !canInCompany(company, 'time:self:write') || clockBusy) return;
      const projectId = Number($<HTMLSelectElement>('clock-project').value);
      if (!projectId) {
        opts.onShowBanner(t('Velg et prosjekt først.', 'Select a project first.'), 'err');
        return;
      }
      const activity = $<HTMLInputElement>('clock-activity').value.trim() || t('Arbeid', 'Work');
      const kind = $<HTMLSelectElement>('clock-kind').value as EntryKind;
      const btn = $<HTMLButtonElement>('btn-clock-start');
      if (btn.disabled) return;
      setClockControlsBusy(true);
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
          errorMessage(err, t('Kunne ikke starte stempling.', 'Could not start timer.')),
          'err',
        );
      } finally {
        setClockControlsBusy(false);
        btn.textContent = t('▶ Start', '▶ Start');
      }
    });

    $('btn-clock-pause').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company || !canInCompany(company, 'time:self:write') || clockBusy) return;
      const btn = $<HTMLButtonElement>('btn-clock-pause');
      if (btn.disabled) return;
      setClockControlsBusy(true);
      try {
        activeClock = await api.pauseMyClock(company.id);
        clockFetchedAt = Date.now();
        renderClock();
      } catch (err) {
        opts.onShowBanner(
          errorMessage(err, t('Kunne ikke pause.', 'Could not pause timer.')),
          'err',
        );
      } finally {
        setClockControlsBusy(false);
      }
    });

    $('btn-clock-resume').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company || !canInCompany(company, 'time:self:write') || clockBusy) return;
      const btn = $<HTMLButtonElement>('btn-clock-resume');
      if (btn.disabled) return;
      setClockControlsBusy(true);
      try {
        activeClock = await api.resumeMyClock(company.id);
        clockFetchedAt = Date.now();
        renderClock();
      } catch (err) {
        opts.onShowBanner(
          errorMessage(err, t('Kunne ikke gjenoppta.', 'Could not resume timer.')),
          'err',
        );
      } finally {
        setClockControlsBusy(false);
      }
    });

    $('btn-clock-stop').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company || !canInCompany(company, 'time:self:write') || clockBusy) return;
      const breakInput = $<HTMLInputElement>('clock-stop-break');
      const brk = parseBreakMinutes(breakInput);
      if (brk === null) {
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
      const btn = $<HTMLButtonElement>('btn-clock-stop');
      if (btn.disabled) return;
      setClockControlsBusy(true);
      btn.textContent = t('Lagrer …', 'Saving …');
      let stopMsg: string | null = null;
      try {
        const entry = await api.stopMyClock(company.id, { break_minutes: brk });
        activeClock = null;
        breakInput.value = '0';
        renderClock();
        const entryDurNb = formatDuration(
          resolveDurationSeconds(entry.duration_seconds, entry.hours),
          'nb',
        );
        const entryDurEn = formatDuration(
          resolveDurationSeconds(entry.duration_seconds, entry.hours),
          'en',
        );
        stopMsg = t(
          `Stempling lagret: ${entryDurNb} på ${entry.project_name}.`,
          `Timer saved: ${entryDurEn} on ${entry.project_name}.`,
        );
      } catch (err) {
        opts.onShowBanner(
          errorMessage(err, t('Kunne ikke stoppe stempling.', 'Could not stop timer.')),
          'err',
        );
      } finally {
        setClockControlsBusy(false);
        btn.textContent = t('⏹ Stopp og lagre', '⏹ Stop & save');
      }
      if (stopMsg !== null) {
        opts.onShowBanner(stopMsg);
        await refreshAfterWrite(opts.onRefreshWeek, opts.onShowBanner, stopMsg);
      }
    });

    $('quick-entry-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const company = opts.getCompany();
      if (!company || !canInCompany(company, 'time:self:write')) return;
      const projectSelect = $<HTMLSelectElement>('qe-project');
      const project_id = Number(projectSelect.value);
      if (!Number.isInteger(project_id) || project_id <= 0) {
        projectSelect.focus();
        opts.onShowBanner(t('Velg et prosjekt først.', 'Select a project first.'), 'err');
        return;
      }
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
      const startInput = $<HTMLInputElement>('qe-start');
      const endInput = $<HTMLInputElement>('qe-end');
      const startTime = startInput.value;
      const endTime = endInput.value;
      const breakInput = $<HTMLInputElement>('qe-break');
      const description = $<HTMLInputElement>('qe-desc').value.trim();
      const billable = $<HTMLInputElement>('qe-billable').checked;

      let hours: string | null = null;
      let duration_minutes: number | null = null;
      let started_at: string | null = null;
      let ended_at: string | null = null;
      let break_minutes = 0;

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
        const parsedBreak = parseBreakMinutes(breakInput);
        if (parsedBreak === null) {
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
        if (computeRangeSeconds(startTime, endTime, 0) === null) {
          endInput.focus();
          opts.onShowBanner(
            t('Slutt må være etter start', 'End time must be after start time'),
            'err',
          );
          return;
        }
        if (computeRangeSeconds(startTime, endTime, parsedBreak) === null) {
          breakInput.focus();
          opts.onShowBanner(
            t(
              'Pausen må være kortere enn arbeidstiden.',
              'Break must be shorter than the work duration.',
            ),
            'err',
          );
          return;
        }
        break_minutes = parsedBreak;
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
      if (submitBtn.disabled) return;
      submitBtn.disabled = true;
      submitBtn.textContent = t('Lagrer …', 'Saving …');
      let savedMsg: string | null = null;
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
        hoursInput.value = '';
        startInput.value = '';
        endInput.value = '';
        $<HTMLInputElement>('qe-desc').value = '';
        updateRangePreview();
        savedMsg = t('Timeregistrering lagret.', 'Time entry saved.');
      } catch (err) {
        opts.onShowBanner(
          errorMessage(err, t('Kunne ikke lagre registreringen.', 'Could not save the entry.')),
          'err',
        );
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = t('Lagre timeregistrering', 'Save time entry');
      }
      if (savedMsg !== null) {
        opts.onShowBanner(savedMsg);
        opts.onSelectWorkedDate(worked_on);
        await refreshAfterWrite(opts.onRefreshWeek, opts.onShowBanner, savedMsg);
      }
    });

    $('btn-export-csv').addEventListener('click', async () => {
      const company = opts.getCompany();
      if (!company) return;
      const btn = $<HTMLButtonElement>('btn-export-csv');
      if (btn.disabled) return;
      const fra = $<HTMLInputElement>('sum-from').value;
      const til = $<HTMLInputElement>('sum-to').value;
      if (!fra || !til) {
        opts.onShowBanner(
          t('Velg både fra- og til-dato.', 'Choose both start and end dates.'),
          'err',
        );
        return;
      }
      if (fra > til) {
        opts.onShowBanner(
          t('Fra-dato kan ikke være etter til-dato.', 'Start date cannot be after end date.'),
          'err',
        );
        return;
      }
      btn.disabled = true;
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
          errorMessage(err, t('Kunne ikke eksportere CSV.', 'Could not export CSV.')),
          'err',
        );
      } finally {
        btn.disabled = false;
      }
    });
  }

  return { renderClock, refreshClock, updateRangePreview, wireEvents };
}
