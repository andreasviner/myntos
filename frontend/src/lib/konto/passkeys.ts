/**
 * Passkeys (WebAuthn / FIDO2) section (`#passnokler`) extracted from `/konto/`.
 */

import { ApiError, type Session } from '../api';
import {
  beginPasskeyRegistration,
  finishPasskeyRegistration,
  listPasskeys,
  revokePasskey,
  type PasskeyInfo,
} from '../api_byraa_dev';
import {
  base64UrlToBuffer,
  bufferToBase64Url,
  describePasskeyAlgorithm,
} from '../byraa';
import { el, maybe, setStatus, show } from '../dom';
import { t } from '../i18n';
import { isBankidAccount } from '../signin';
import { renderReauthProviderLinks } from './signin_methods';

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export interface KontoPasskeysController {
  refresh(): Promise<void>;
  syncProofFields(): void;
}

export function mountKontoPasskeys(options: {
  getSession: () => Session;
  timeFormatter: Intl.DateTimeFormat;
}): KontoPasskeysController {
  const passkeyStatus = el<HTMLParagraphElement>('#passkey-status');
  const passkeyLoading = el<HTMLDivElement>('#passkey-laster');
  const passkeyBankid = el<HTMLParagraphElement>('#passkey-bankid');
  const passkeyUnsupported = el<HTMLParagraphElement>('#passkey-ikke-stottet');
  const passkeyForm = el<HTMLFormElement>('#passkey-form');
  const passkeyNameInput = el<HTMLInputElement>('#passkey-navn');
  const passkeyPassField = el<HTMLLabelElement>('#passkey-passord-felt');
  const passkeyPassInput = el<HTMLInputElement>('#passkey-passord');
  const passkeyTotpField = el<HTMLLabelElement>('#passkey-totp-felt');
  const passkeyTotpInput = el<HTMLInputElement>('#passkey-totp');
  const passkeyReauthLinks = maybe<HTMLDivElement>('#passkey-ny-innlogging', passkeyForm);
  const passkeyAddBtn = el<HTMLButtonElement>('#passkey-legg-til');
  const passkeyEmpty = el<HTMLParagraphElement>('#passkey-tom');
  const passkeyList = el<HTMLUListElement>('#passkey-liste');

  function syncProofFields(): void {
    const user = options.getSession().user;
    const bankid = isBankidAccount(user);
    show(passkeyPassField, !bankid && user.has_password);
    show(passkeyTotpField, !bankid && Boolean(user.totp_enabled));
    if (!user.totp_enabled) passkeyTotpInput.value = '';
  }

  function passkeyRow(pk: PasskeyInfo): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const title = document.createElement('strong');
    title.setAttribute('data-no-translate', '');
    title.textContent = pk.device_name;
    const meta = document.createElement('span');
    meta.className = 'tider';
    const lastUsed = pk.last_used_at
      ? ` · Sist brukt ${options.timeFormatter.format(new Date(pk.last_used_at))}`
      : '';
    meta.textContent =
      `${describePasskeyAlgorithm(pk.algorithm)} · Lagt til ${options.timeFormatter.format(new Date(pk.created_at))}${lastUsed}`;
    text.append(title, meta);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Fjern';
    removeBtn.addEventListener('click', () => {
      if (removeBtn.disabled) return;
      removeBtn.disabled = true;
      setStatus(passkeyStatus, '');
      void revokePasskey(pk.id)
        .then(() => refresh())
        .then(() => {
          setStatus(passkeyStatus, `Passnøkkelen «${pk.device_name}» er fjernet.`, 'ok');
        })
        .catch((error: unknown) => {
          setStatus(passkeyStatus, errorMessage(error, 'Vi fikk ikke fjernet passnøkkelen.'));
          removeBtn.disabled = false;
        });
    });

    item.append(text, removeBtn);
    return item;
  }

  async function refresh(): Promise<void> {
    const user = options.getSession().user;
    const bankid = isBankidAccount(user);
    const webauthnSupported =
      typeof window !== 'undefined' &&
      typeof window.PublicKeyCredential !== 'undefined' &&
      typeof navigator.credentials?.create === 'function';

    show(passkeyBankid, bankid);
    show(passkeyUnsupported, !bankid && !webauthnSupported);
    show(passkeyForm, !bankid && webauthnSupported);
    syncProofFields();

    try {
      const items = await listPasskeys();
      passkeyList.replaceChildren(...items.map(passkeyRow));
      show(passkeyEmpty, !bankid && items.length === 0);
    } catch (error: unknown) {
      setStatus(passkeyStatus, errorMessage(error, 'Vi fikk ikke hentet passnøklene dine.'));
    } finally {
      passkeyLoading.hidden = true;
    }
  }

  passkeyForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (passkeyAddBtn.disabled) return;
    setStatus(passkeyStatus, '');
    passkeyReauthLinks?.replaceChildren();
    const user = options.getSession().user;
    if (user.has_password && passkeyPassInput.value === '') {
      setStatus(passkeyStatus, 'Skriv inn passordet ditt for å fortsette.');
      passkeyPassInput.focus();
      return;
    }
    if (user.totp_enabled && passkeyTotpInput.value.trim() === '') {
      setStatus(passkeyStatus, 'Skriv inn engangskoden din for å fortsette.');
      passkeyTotpInput.focus();
      return;
    }
    const name = passkeyNameInput.value.trim() || 'Min passnøkkel';
    passkeyAddBtn.disabled = true;
    passkeyAddBtn.textContent = 'Venter på enheten …';

    try {
      const opts = await beginPasskeyRegistration({
        password: user.has_password ? passkeyPassInput.value : null,
        totp_code: user.totp_enabled ? passkeyTotpInput.value.trim() : null,
      });
      const publicKey: PublicKeyCredentialCreationOptions = {
        challenge: base64UrlToBuffer(opts.challenge),
        rp: opts.rp,
        user: {
          id: base64UrlToBuffer(opts.user.id),
          name: opts.user.name,
          displayName: opts.user.displayName,
        },
        pubKeyCredParams: opts.pubKeyCredParams,
        timeout: opts.timeout,
        attestation: opts.attestation,
        excludeCredentials: opts.excludeCredentials.map((c) => ({
          type: c.type,
          id: base64UrlToBuffer(c.id),
        })),
        authenticatorSelection: opts.authenticatorSelection,
      };
      const created = await navigator.credentials.create({ publicKey });
      if (
        created === null ||
        !(created instanceof PublicKeyCredential) ||
        (typeof AuthenticatorAttestationResponse !== 'undefined' &&
          !(created.response instanceof AuthenticatorAttestationResponse))
      ) {
        throw new Error('Registreringen ble avbrutt.');
      }
      const response = created.response as AuthenticatorAttestationResponse;
      const transports =
        typeof response.getTransports === 'function' ? response.getTransports() : [];
      await finishPasskeyRegistration({
        credential_id: bufferToBase64Url(created.rawId),
        client_data_json: bufferToBase64Url(response.clientDataJSON),
        attestation_object: bufferToBase64Url(response.attestationObject),
        device_name: name,
        transports,
      });
      passkeyNameInput.value = '';
      passkeyPassInput.value = '';
      passkeyTotpInput.value = '';
      await refresh();
      setStatus(passkeyStatus, `Passnøkkelen «${name}» er registrert og klar til bruk.`, 'ok');
    } catch (error: unknown) {
      if (
        passkeyReauthLinks !== null &&
        error instanceof ApiError &&
        error.code === 'reauthentication_required' &&
        !user.has_password
      ) {
        renderReauthProviderLinks(passkeyReauthLinks, user.providers, '/konto/#passnokler');
      }
      const isAlreadyRegistered =
        error instanceof DOMException && error.name === 'InvalidStateError';
      setStatus(
        passkeyStatus,
        error instanceof ApiError
          ? error.message
          : isAlreadyRegistered
            ? t(
                'Denne enheten har allerede en registrert passnøkkel for kontoen.',
                'This device already has a passkey registered for this account.',
              )
            : 'Registrering av passnøkkel ble avbrutt eller feilet.',
      );
    } finally {
      passkeyAddBtn.disabled = false;
      passkeyAddBtn.textContent = 'Registrer ny passnøkkel';
    }
  });

  window.addEventListener('pagehide', () => {
    passkeyPassInput.value = '';
    passkeyTotpInput.value = '';
  });

  return { refresh, syncProofFields };
}
