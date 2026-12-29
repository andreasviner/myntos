/**
 * Shared controller for the «Fristpåminnelser på e-post» card on `/konto/` and `/frister/`.
 */

import {
  ApiError,
  getNotificationPreferences,
  updateNotificationPreferences,
  type DeadlineEmailStage,
  type NotificationPreferences,
} from './api';
import { clearStatus, el, setStatus, show } from './dom';
import { t } from './i18n';

const ALL_STAGES: readonly DeadlineEmailStage[] = [
  'reminder_7d',
  'reminder_24h',
  'reminder_6h',
  'deliverable',
];

export interface DeadlineEmailPrefsController {
  refresh(): Promise<void>;
}

export function mountDeadlineEmailPrefs(): DeadlineEmailPrefsController {
  const badge = el<HTMLSpanElement>('#deadline-email-badge');
  const unconfiguredNote = el<HTMLParagraphElement>('#deadline-email-unconfigured');
  const statusEl = el<HTMLParagraphElement>('#deadline-email-status');
  const enabledInput = el<HTMLInputElement>('#deadline-email-enabled');
  const stagesWrap = el<HTMLFieldSetElement>('#deadline-email-stages-wrap');
  const stageInputs = Array.from(
    document.querySelectorAll<HTMLInputElement>('input[name="deadline-email-stage"]'),
  );

  let currentPrefs: NotificationPreferences | null = null;
  let saveInFlight = false;
  let latestRefreshPending = false;
  let refreshSeq = 0;

  function applyState(prefs: NotificationPreferences): void {
    currentPrefs = prefs;
    enabledInput.checked = prefs.deadline_email_enabled;
    badge.textContent = prefs.deadline_email_enabled ? t('Aktiv', 'Active') : t('Av', 'Off');
    badge.dataset.active = String(prefs.deadline_email_enabled);
    show(unconfiguredNote, !prefs.deadline_email_configured);
    show(stagesWrap, prefs.deadline_email_enabled);

    const activeSet = new Set(prefs.deadline_email_stages);
    for (const input of stageInputs) {
      input.checked = activeSet.has(input.value as DeadlineEmailStage);
    }
  }

  function syncDisabled(): void {
    const disabled = saveInFlight || latestRefreshPending || currentPrefs === null;
    enabledInput.disabled = disabled;
    for (const input of stageInputs) {
      input.disabled = disabled;
    }
  }

  function selectedStages(): DeadlineEmailStage[] {
    return stageInputs
      .filter((input) => input.checked)
      .map((input) => input.value as DeadlineEmailStage)
      .filter((stage) => ALL_STAGES.includes(stage));
  }

  async function save(
    nextEnabled: boolean,
    nextStages: DeadlineEmailStage[],
  ): Promise<void> {
    if (saveInFlight || latestRefreshPending || currentPrefs === null) return;
    const prev = currentPrefs;
    clearStatus(statusEl);
    // Invalidate any earlier in-flight refresh so stale pre-save server state
    // cannot overwrite the mutation or prematurely unlock controls.
    refreshSeq += 1;
    latestRefreshPending = false;
    saveInFlight = true;
    syncDisabled();
    try {
      const updated = await updateNotificationPreferences({
        deadline_email_enabled: nextEnabled,
        deadline_email_stages: nextStages,
      });
      refreshSeq += 1;
      latestRefreshPending = false;
      applyState(updated);
      setStatus(
        statusEl,
        updated.deadline_email_enabled
          ? t(
              'Fristpåminnelser på e-post er oppdatert.',
              'Deadline email reminders updated.',
            )
          : t(
              'Fristpåminnelser på e-post er slått av.',
              'Deadline email reminders turned off.',
            ),
        'ok',
      );
    } catch (error: unknown) {
      applyState(prev);
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke lagre innstillingene for fristpåminnelser.',
              'Could not save deadline reminder settings.',
            ),
      );
    } finally {
      saveInFlight = false;
      syncDisabled();
    }
  }

  enabledInput.addEventListener('change', () => {
    const nextEnabled = enabledInput.checked;
    const chosen = selectedStages();
    const stagesToSend: DeadlineEmailStage[] =
      nextEnabled && chosen.length === 0 ? ['reminder_7d', 'reminder_24h'] : chosen;
    void save(nextEnabled, stagesToSend);
  });

  for (const input of stageInputs) {
    input.addEventListener('change', () => {
      void save(enabledInput.checked, selectedStages());
    });
  }

  // Disabled until initial preferences load so a failed fetch cannot silently
  // overwrite server settings with blank unchecked defaults.
  syncDisabled();

  async function refresh(): Promise<void> {
    const seq = ++refreshSeq;
    clearStatus(statusEl);
    latestRefreshPending = true;
    syncDisabled();
    try {
      const prefs = await getNotificationPreferences();
      if (seq !== refreshSeq || saveInFlight) return;
      applyState(prefs);
    } catch (error: unknown) {
      if (seq !== refreshSeq || saveInFlight) return;
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke hente innstillinger for fristpåminnelser.',
              'Could not load deadline reminder settings.',
            ),
      );
    } finally {
      if (seq === refreshSeq) {
        latestRefreshPending = false;
        syncDisabled();
      }
    }
  }

  return { refresh };
}
