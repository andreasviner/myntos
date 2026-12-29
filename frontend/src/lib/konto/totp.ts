/**
 * TOTP two-factor authentication controller extracted from `/konto/`.
 */

import {
  ApiError,
  confirmTotpSetup,
  disableTotp,
  getTotpStatus,
  regenerateTotpRecoveryCodes,
  startTotpSetup,
  type Session,
  type TotpStatus,
} from '../api';
import { el, setStatus, show } from '../dom';
import { renderQrSvg } from '../qrcode';
import { isBankidAccount } from '../signin';

export interface KontoTotpDeps {
  getSession: () => Session;
  dateFormatter: Intl.DateTimeFormat;
  onTotpEnabledChanged: (enabled: boolean) => Promise<void>;
  onSessionsInvalidated?: () => Promise<void>;
}

export interface KontoTotpController {
  refresh(): Promise<void>;
}

function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function mountKontoTotp(deps: KontoTotpDeps): KontoTotpController {
  const totpStatusEl = el<HTMLParagraphElement>('#totp-status');
  const totpLoading = el<HTMLDivElement>('#totp-laster');
  const totpOff = el<HTMLDivElement>('#totp-av');
  const totpOn = el<HTMLDivElement>('#totp-pa');
  const totpStartBtn = el<HTMLButtonElement>('#totp-start');
  const totpSetupPassForm = el<HTMLFormElement>('#totp-setup-passord');
  const totpSetupPassInput = el<HTMLInputElement>('input[name="totp-setup-password"]');
  const totpSetupNextBtn = el<HTMLButtonElement>('#totp-setup-next');
  const totpConfirmForm = el<HTMLFormElement>('#totp-confirm-form');
  const totpConfirmCode = el<HTMLInputElement>('#totp-confirm-code');
  const totpConfirmSubmit = el<HTMLButtonElement>('#totp-confirm-submit');
  const totpQrBox = el<HTMLDivElement>('#totp-qr');
  const totpSecretText = el<HTMLElement>('#totp-secret-text');
  const totpRecoveryBox = el<HTMLDivElement>('#totp-recovery-box');
  const totpRecoveryList = el<HTMLUListElement>('#totp-recovery-list');
  const totpRegenStart = el<HTMLButtonElement>('#totp-regen-start');
  const totpRegenForm = el<HTMLFormElement>('#totp-regen-form');
  const totpRegenPass = el<HTMLInputElement>('input[name="totp-regen-password"]');
  const totpRegenCode = el<HTMLInputElement>('input[name="totp-regen-code"]');
  const totpRegenSubmit = el<HTMLButtonElement>('#totp-regen-submit');
  const totpDisableStart = el<HTMLButtonElement>('#totp-disable-start');
  const totpDisableForm = el<HTMLFormElement>('#totp-disable-form');
  const totpDisablePass = el<HTMLInputElement>('input[name="totp-disable-password"]');
  const totpDisableCode = el<HTMLInputElement>('input[name="totp-disable-code"]');
  const totpDisableUnderstood = el<HTMLInputElement>('#totp-disable-forstar');
  const totpDisableSubmit = el<HTMLButtonElement>('#totp-disable-submit');

  let currentTotpSecret = '';
  let shownRecoveryCodes: string[] = [];

  function clearStatusOf(node: HTMLElement): void {
    setStatus(node, '');
  }

  function formatSecret(secret: string): string {
    return secret.replace(/(.{4})/g, '$1 ').trim();
  }

  function clearTotpSetupState(): void {
    currentTotpSecret = '';
    totpQrBox.replaceChildren();
    totpSecretText.textContent = '';
    totpSetupPassForm.reset();
    totpConfirmForm.reset();
    show(totpSetupPassForm, false);
    show(totpConfirmForm, false);
  }

  function renderRecoveryCodes(codes: string[]): void {
    shownRecoveryCodes = [...codes];
    totpRecoveryList.replaceChildren(
      ...codes.map((code) => {
        const li = document.createElement('li');
        li.setAttribute('data-no-translate', '');
        li.textContent = code;
        return li;
      }),
    );
    show(totpRecoveryBox, codes.length > 0);
  }

  function clearRecoveryCodes(): void {
    shownRecoveryCodes = [];
    totpRecoveryList.replaceChildren();
    show(totpRecoveryBox, false);
  }

  function renderTotp(state: TotpStatus): void {
    const user = deps.getSession().user;
    const bankid = isBankidAccount(user);
    show(el('#totp-bankid'), bankid);
    show(el('#totp-uten-passord'), !bankid && !user.has_password);
    show(
      el('#totp-utilgjengelig'),
      !bankid && user.has_password && !state.available && !state.enabled,
    );

    const passwordAccount = !bankid && user.has_password;
    show(
      totpOff,
      passwordAccount &&
        state.available &&
        !state.enabled &&
        totpSetupPassForm.hidden &&
        totpConfirmForm.hidden,
    );
    show(totpOn, passwordAccount && state.enabled);

    if (state.enabled) {
      const since =
        state.confirmed_at !== null
          ? ` (siden ${deps.dateFormatter.format(new Date(state.confirmed_at))})`
          : '';
      const remaining = state.recovery_codes_remaining;
      const codeWord =
        remaining === 1 ? 'ubrukt gjenopprettingskode' : 'ubrukte gjenopprettingskoder';
      el('#totp-pa-oppsummering').textContent =
        `Tofaktorautentisering er slått på${since}. Du har ${remaining} ${codeWord} igjen.`;
      show(el('#totp-pa-handlinger'), totpRegenForm.hidden && totpDisableForm.hidden);
    }
  }

  async function refresh(): Promise<void> {
    try {
      const state = await getTotpStatus();
      renderTotp(state);
    } catch (error: unknown) {
      setStatus(
        totpStatusEl,
        message(error, 'Vi fikk ikke hentet status for tofaktorautentisering.'),
      );
    } finally {
      totpLoading.hidden = true;
    }
  }

  totpStartBtn.addEventListener('click', () => {
    clearStatusOf(totpStatusEl);
    clearTotpSetupState();
    clearRecoveryCodes();
    show(totpOff, false);
    show(totpSetupPassForm, true);
    totpSetupNextBtn.disabled = true;
    totpSetupPassInput.focus();
  });

  totpSetupPassInput.addEventListener('input', () => {
    totpSetupNextBtn.disabled = totpSetupPassInput.value === '';
  });

  el('#totp-setup-cancel').addEventListener('click', () => {
    clearTotpSetupState();
    clearStatusOf(totpStatusEl);
    show(totpOff, true);
  });

  totpSetupPassForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (totpSetupNextBtn.disabled) return;
    totpSetupNextBtn.disabled = true;
    clearStatusOf(totpStatusEl);
    void startTotpSetup(totpSetupPassInput.value)
      .then((setup) => {
        totpSetupPassForm.reset();
        currentTotpSecret = setup.secret;
        totpSecretText.textContent = formatSecret(setup.secret);
        totpQrBox.replaceChildren(renderQrSvg(setup.otpauth_uri));
        show(totpSetupPassForm, false);
        show(totpConfirmForm, true);
        totpConfirmSubmit.disabled = true;
        totpConfirmCode.focus();
      })
      .catch((error: unknown) => {
        setStatus(totpStatusEl, message(error, 'Vi fikk ikke startet oppsettet.'));
        totpSetupNextBtn.disabled = totpSetupPassInput.value === '';
      });
  });

  el('#totp-copy-secret').addEventListener('click', () => {
    if (currentTotpSecret === '') return;
    if (typeof navigator.clipboard?.writeText !== 'function') {
      setStatus(totpStatusEl, 'Kunne ikke kopiere automatisk. Merk og kopier nøkkelen manuelt.');
      return;
    }
    void navigator.clipboard
      .writeText(currentTotpSecret)
      .then(() => {
        setStatus(totpStatusEl, 'Nøkkelen er kopiert til utklippstavlen.', 'ok');
      })
      .catch(() => {
        setStatus(totpStatusEl, 'Kunne ikke kopiere automatisk. Merk og kopier nøkkelen manuelt.');
      });
  });

  totpConfirmCode.addEventListener('input', () => {
    totpConfirmSubmit.disabled = totpConfirmCode.value.trim() === '';
  });

  el('#totp-confirm-cancel').addEventListener('click', () => {
    clearTotpSetupState();
    clearStatusOf(totpStatusEl);
    show(totpOff, true);
  });

  totpConfirmForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (totpConfirmSubmit.disabled) return;
    totpConfirmSubmit.disabled = true;
    clearStatusOf(totpStatusEl);
    void confirmTotpSetup(totpConfirmCode.value.trim())
      .then(async ({ recovery_codes: codes }) => {
        clearTotpSetupState();
        renderRecoveryCodes(codes);
        await deps.onTotpEnabledChanged(true).catch(() => undefined);
        await deps.onSessionsInvalidated?.().catch(() => undefined);
        await refresh().catch(() => undefined);
        setStatus(
          totpStatusEl,
          'Tofaktorautentisering er slått på. Husk å lagre gjenopprettingskodene under.',
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(totpStatusEl, message(error, 'Vi fikk ikke bekreftet engangskoden.'));
        totpConfirmSubmit.disabled = totpConfirmCode.value.trim() === '';
        totpConfirmCode.select();
        totpConfirmCode.focus();
      });
  });

  el('#totp-copy-codes').addEventListener('click', () => {
    if (shownRecoveryCodes.length === 0) return;
    if (typeof navigator.clipboard?.writeText !== 'function') {
      setStatus(totpStatusEl, 'Kunne ikke kopiere automatisk. Merk eller last ned kodene.');
      return;
    }
    void navigator.clipboard
      .writeText(shownRecoveryCodes.join('\n'))
      .then(() => {
        setStatus(totpStatusEl, 'Gjenopprettingskodene er kopiert til utklippstavlen.', 'ok');
      })
      .catch(() => {
        setStatus(totpStatusEl, 'Kunne ikke kopiere automatisk. Merk eller last ned kodene.');
      });
  });

  el('#totp-download-codes').addEventListener('click', () => {
    if (shownRecoveryCodes.length === 0) return;
    const text =
      `Gjenopprettingskoder for Myntos (${deps.getSession().user.email})\n` +
      'Hver kode kan brukes en gang hvis du mister tilgangen til autentiseringsappen.\n\n' +
      `${shownRecoveryCodes.join('\n')}\n`;
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'myntos-gjenopprettingskoder.txt';
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  el('#totp-dismiss-codes').addEventListener('click', () => {
    clearRecoveryCodes();
    clearStatusOf(totpStatusEl);
  });

  totpRegenStart.addEventListener('click', () => {
    clearStatusOf(totpStatusEl);
    clearRecoveryCodes();
    totpRegenForm.reset();
    totpRegenSubmit.disabled = true;
    show(el('#totp-pa-handlinger'), false);
    show(totpDisableForm, false);
    show(totpRegenForm, true);
    totpRegenPass.focus();
  });

  function updateRegenTotp(): void {
    totpRegenSubmit.disabled = totpRegenPass.value === '' || totpRegenCode.value.trim() === '';
  }

  totpRegenPass.addEventListener('input', updateRegenTotp);
  totpRegenCode.addEventListener('input', updateRegenTotp);

  el('#totp-regen-cancel').addEventListener('click', () => {
    totpRegenForm.reset();
    clearStatusOf(totpStatusEl);
    show(totpRegenForm, false);
    show(el('#totp-pa-handlinger'), true);
  });

  totpRegenForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (totpRegenSubmit.disabled) return;
    totpRegenSubmit.disabled = true;
    clearStatusOf(totpStatusEl);
    void regenerateTotpRecoveryCodes(totpRegenPass.value, totpRegenCode.value.trim())
      .then(async ({ recovery_codes: codes }) => {
        totpRegenForm.reset();
        show(totpRegenForm, false);
        show(el('#totp-pa-handlinger'), true);
        renderRecoveryCodes(codes);
        await deps.onSessionsInvalidated?.().catch(() => undefined);
        await refresh().catch(() => undefined);
        setStatus(
          totpStatusEl,
          'Nye gjenopprettingskoder er laget. De gamle virker ikke lenger.',
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(totpStatusEl, message(error, 'Vi fikk ikke laget nye gjenopprettingskoder.'));
        updateRegenTotp();
      });
  });

  function updateDisableTotp(): void {
    totpDisableSubmit.disabled =
      !totpDisableUnderstood.checked ||
      totpDisablePass.value === '' ||
      totpDisableCode.value.trim() === '';
  }

  totpDisableStart.addEventListener('click', () => {
    clearStatusOf(totpStatusEl);
    clearRecoveryCodes();
    totpDisableForm.reset();
    updateDisableTotp();
    show(el('#totp-pa-handlinger'), false);
    show(totpRegenForm, false);
    show(totpDisableForm, true);
    totpDisablePass.focus();
  });

  totpDisablePass.addEventListener('input', updateDisableTotp);
  totpDisableCode.addEventListener('input', updateDisableTotp);
  totpDisableUnderstood.addEventListener('change', updateDisableTotp);

  el('#totp-disable-cancel').addEventListener('click', () => {
    totpDisableForm.reset();
    clearStatusOf(totpStatusEl);
    show(totpDisableForm, false);
    show(el('#totp-pa-handlinger'), true);
  });

  totpDisableForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (totpDisableSubmit.disabled) return;
    totpDisableSubmit.disabled = true;
    clearStatusOf(totpStatusEl);
    void disableTotp(totpDisablePass.value, totpDisableCode.value.trim())
      .then(async () => {
        totpDisableForm.reset();
        show(totpDisableForm, false);
        clearRecoveryCodes();
        await deps.onTotpEnabledChanged(false).catch(() => undefined);
        await deps.onSessionsInvalidated?.().catch(() => undefined);
        await refresh().catch(() => undefined);
        setStatus(totpStatusEl, 'Tofaktorautentisering er slått av.', 'ok');
      })
      .catch((error: unknown) => {
        setStatus(totpStatusEl, message(error, 'Vi fikk ikke slått av tofaktorautentisering.'));
        updateDisableTotp();
      });
  });

  window.addEventListener('pagehide', () => {
    const wasInSetup = !totpSetupPassForm.hidden || !totpConfirmForm.hidden;
    clearTotpSetupState();
    if (wasInSetup) show(totpOff, true);
    totpRegenForm.reset();
    show(totpRegenForm, false);
    updateRegenTotp();
    totpDisableForm.reset();
    show(totpDisableForm, false);
    updateDisableTotp();
    if (!totpOn.hidden) show(el('#totp-pa-handlinger'), true);
    clearRecoveryCodes();
  });

  return { refresh };
}
