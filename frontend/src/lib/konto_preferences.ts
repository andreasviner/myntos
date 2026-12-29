/**
 * Account-level preferences & biometric device list helpers for `/konto/`.
 */

import {
  ApiError,
  listBiometricDevices,
  revokeAllBiometricDevices,
  revokeBiometricDevice,
  type BiometricDevice,
  type User,
} from './api';
import { clearStatus, el, setStatus, show } from './dom';
import { LANG_EVENT, currentLanguage, setLanguage, t, type AppLanguage } from './i18n';
import {
  isMottakDirectAccountEnabled,
  saveMottakDirectAccountPreference,
} from './mottak_account_picker';

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** Mount language + Mottatt direct-account preferences on `/konto/`. */
export function mountKontoPreferences(options: {
  getUser: () => User | null;
  onUserUpdated: (patch: Partial<User>) => void;
  onLanguageChanged: () => void;
}): { syncFromSession: (user: User) => void } {
  const sprakSelect = el<HTMLSelectElement>('#sprak-velger');
  const sprakStatus = el<HTMLParagraphElement>('#sprak-status');
  const mottakAccountCheck = el<HTMLInputElement>('#mottak-direkte-konto');
  const mottakAccountStatus = el<HTMLParagraphElement>('#mottak-direkte-konto-status');

  sprakSelect.value = currentLanguage();
  document.addEventListener(LANG_EVENT, () => {
    sprakSelect.value = currentLanguage();
    options.onLanguageChanged();
  });

  sprakSelect.addEventListener('change', () => {
    const next: AppLanguage = sprakSelect.value === 'en' ? 'en' : 'nb';
    void setLanguage(next, { persist: true, syncAccount: true })
      .then(() => {
        setStatus(
          sprakStatus,
          t('Språkinnstillingen er lagret.', 'Language preference saved.'),
          'ok',
        );
      })
      .catch(() => undefined);
  });

  mottakAccountCheck.addEventListener('change', () => {
    const enabled = mottakAccountCheck.checked;
    const user = options.getUser();
    mottakAccountCheck.disabled = true;
    clearStatus(mottakAccountStatus);
    void saveMottakDirectAccountPreference(user, enabled, { throwOnError: true })
      .then((saved) => {
        mottakAccountCheck.checked = saved;
        options.onUserUpdated({ mottak_direct_account: saved });
        setStatus(
          mottakAccountStatus,
          saved
            ? t(
                'Kontonummer velges nå direkte når du bokfører under Innboks.',
                'Account numbers are now selected directly when booking under Inbox.',
              )
            : t(
                'Kategorilisten vises igjen som standard når du bokfører under Innboks.',
                'The category list is shown by default again when booking under Inbox.',
              ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        mottakAccountCheck.checked = !enabled;
        setStatus(
          mottakAccountStatus,
          errorMessage(
            error,
            t('Vi fikk ikke lagret innstillingen.', 'Could not save the setting.'),
          ),
        );
      })
      .finally(() => {
        mottakAccountCheck.disabled = false;
      });
  });

  return {
    syncFromSession(user: User): void {
      sprakSelect.value = currentLanguage();
      mottakAccountCheck.checked = isMottakDirectAccountEnabled(user);
    },
  };
}

/** Mount the biometric mobile-device management list on `/konto/`. */
export function mountKontoBiometricDevices(timeFormatter: Intl.DateTimeFormat): {
  refresh: () => Promise<void>;
} {
  const enTimeFormatter = new Intl.DateTimeFormat('en-GB', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
  const biometricStatus = el<HTMLParagraphElement>('#mobilenhet-status');
  const biometricList = el<HTMLUListElement>('#mobilenhet-liste');
  const biometricEmpty = el<HTMLParagraphElement>('#mobilenhet-tom');
  const revokeAllDevicesBtn = el<HTMLButtonElement>('#fjern-alle-mobilenheter');

  function biometricDeviceRow(row: BiometricDevice): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const name = document.createElement('span');
    name.className = 'enhet';
    name.setAttribute('data-no-translate', '');
    name.textContent = row.device_name;
    text.append(name);

    const badge = document.createElement('span');
    badge.className = 'her';
    badge.textContent =
      row.platform === 'ios'
        ? 'iOS · Face ID'
        : t('Android · Biometri', 'Android · Biometrics');
    text.append(badge);

    const times = document.createElement('span');
    times.className = 'tider';
    const createdDate = new Date(row.created_at);
    const lastUsedDate = row.last_used_at !== null ? new Date(row.last_used_at) : null;
    const lastUsed =
      lastUsedDate !== null
        ? t(
            `, sist brukt ${timeFormatter.format(lastUsedDate)}`,
            `, last used ${enTimeFormatter.format(lastUsedDate)}`,
          )
        : t(', ikke brukt ennå', ', not used yet');
    times.textContent =
      t(
        `Aktivert ${timeFormatter.format(createdDate)}`,
        `Activated ${enTimeFormatter.format(createdDate)}`,
      ) + lastUsed;
    text.append(times);
    item.append(text);

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost btn-small';
    button.textContent = t('Fjern', 'Remove');
    button.addEventListener('click', () => {
      if (button.disabled) return;
      button.disabled = true;
      void revokeBiometricDevice(row.id)
        .then(refresh)
        .then(() => {
          setStatus(
            biometricStatus,
            t(`«${row.device_name}» er fjernet.`, `"${row.device_name}" has been removed.`),
            'ok',
          );
        })
        .catch((error: unknown) => {
          setStatus(
            biometricStatus,
            errorMessage(
              error,
              t('Vi fikk ikke fjernet mobilenheten.', 'Could not remove the mobile device.'),
            ),
          );
          button.disabled = false;
        });
    });
    item.append(button);
    return item;
  }

  async function refresh(): Promise<void> {
    clearStatus(biometricStatus);
    try {
      const rows = await listBiometricDevices();
      biometricList.replaceChildren(...rows.map(biometricDeviceRow));
      show(biometricEmpty, rows.length === 0);
      show(revokeAllDevicesBtn, rows.length > 1);
    } catch (error: unknown) {
      setStatus(
        biometricStatus,
        errorMessage(
          error,
          t('Vi fikk ikke hentet mobilenhetene.', 'Could not load the mobile devices.'),
        ),
      );
    } finally {
      el('#mobilenhet-laster').hidden = true;
    }
  }

  revokeAllDevicesBtn.addEventListener('click', () => {
    if (revokeAllDevicesBtn.disabled) return;
    revokeAllDevicesBtn.disabled = true;
    void revokeAllBiometricDevices()
      .then(refresh)
      .then(() => {
        setStatus(
          biometricStatus,
          t(
            'Alle mobilenheter med biometri er fjernet.',
            'All mobile devices with biometrics have been removed.',
          ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          biometricStatus,
          errorMessage(
            error,
            t('Vi fikk ikke fjernet mobilenhetene.', 'Could not remove the mobile devices.'),
          ),
        );
      })
      .finally(() => {
        revokeAllDevicesBtn.disabled = false;
      });
  });

  return { refresh };
}
