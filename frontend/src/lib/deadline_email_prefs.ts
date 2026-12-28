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
  let saving = false;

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

  function setBusy(busy: boolean): void {
    saving = busy;
    enabledInput.disabled = busy;
    for (const input of stageInputs) {
      input.disabled = busy;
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
    if (saving) return;
    const prev = currentPrefs;
    clearStatus(statusEl);
    setBusy(true);
    try {
      const updated = await updateNotificationPreferences({
        deadline_email_enabled: nextEnabled,
        deadline_email_stages: nextStages,
      });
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
      if (prev !== null) applyState(prev);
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
      setBusy(false);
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

  async function refresh(): Promise<void> {
    clearStatus(statusEl);
    setBusy(true);
    try {
      const prefs = await getNotificationPreferences();
      applyState(prefs);
    } catch (error: unknown) {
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
      setBusy(false);
    }
  }

  return { refresh };
}
