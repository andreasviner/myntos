/**
 * Sign-in methods, federated identity linking (with password/2FA confirmation),
 * BankID switch (with 2FA support), and BankID-to-email switch (`#innloggingsmater`)
 * extracted from `/konto/`.
 */

import {
  ApiError,
  getProviders,
  listAccountIdentities,
  providerStartUrl,
  requestSwitchToEmail,
  startBankidLink,
  startProviderLink,
  unlinkAccountIdentity,
  type AccountIdentity,
  type ProviderSummary,
  type Session,
} from '../api';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { safeExternalHttpsUrl } from '../links';
import { callbackErrorMessage } from '../providers';
import { loadSession } from '../session';
import { describeSignIn, isBankidAccount, providerLabel } from '../signin';

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** True when all confirmation inputs are present for switching an account to BankID. */
export function canConfirmBankidSwitch(input: {
  hasPassword: boolean;
  totpEnabled: boolean;
  understood: boolean;
  password: string;
  totpCode: string;
}): boolean {
  if (!input.understood) return false;
  if (input.hasPassword && input.password === '') return false;
  if (input.totpEnabled && input.totpCode.trim() === '') return false;
  return true;
}

/** Populate «Logg inn på nytt med …» links for passwordless accounts needing a fresh login. */
export function renderReauthProviderLinks(
  container: HTMLElement,
  providers: readonly string[],
  returnTo: string,
): void {
  container.replaceChildren(
    ...providers.map((code) => {
      const link = document.createElement('a');
      link.className = 'btn btn-ghost btn-small';
      link.href = providerStartUrl(code, returnTo);
      link.textContent = `Logg inn på nytt med ${providerLabel(code)}`;
      return link;
    }),
  );
}

export interface KontoSignInMethodsDeps {
  getSession: () => Session;
  onSessionUpdated: (next: Session) => void;
  onEmailDeliveryResolved: (available: boolean) => void;
  timeFormatter: Intl.DateTimeFormat;
  dateFormatter: Intl.DateTimeFormat;
}

export interface KontoSignInMethodsController {
  refresh(): Promise<void>;
  syncProof(): void;
  syncLanguage(): void;
  applyReturnStatus(session: Session): void;
}

export function mountKontoSignInMethods(
  deps: KontoSignInMethodsDeps,
): KontoSignInMethodsController {
  const waysStatus = el<HTMLParagraphElement>('#mater-status');
  const waysReauthLinks = maybe<HTMLDivElement>('#mater-ny-innlogging');
  const linkDialog = el<HTMLDialogElement>('#koble-bekreft-dialog');
  const linkForm = el<HTMLFormElement>('#koble-bekreft-form');
  const linkDialogTitle = el('#koble-dialog-tittel');
  const linkDialogText = el('#koble-dialog-tekst');
  const linkDialogStatus = el<HTMLParagraphElement>('#koble-dialog-status');
  const linkPasswordField = el('#koble-passord-felt');
  const linkPasswordInput = el<HTMLInputElement>('#koble-passord-input');
  const linkTotpField = el('#koble-totp-felt');
  const linkTotpInput = el<HTMLInputElement>('#koble-totp-input');
  const linkConfirmBtn = el<HTMLButtonElement>('#koble-dialog-bekreft');

  const toBankid = el<HTMLFormElement>('#til-bankid');
  const toBankidStatus = el<HTMLParagraphElement>('#til-bankid-status');
  const toBankidConfirm = el<HTMLButtonElement>('#til-bankid-bekreft');
  const toBankidUnderstood = el<HTMLInputElement>('#til-bankid-forstar');
  const toBankidPassword = el<HTMLInputElement>('input[name="bankid-password"]', toBankid);
  const toBankidTotpField = el<HTMLLabelElement>('#til-bankid-totp-felt', toBankid);
  const toBankidTotp = el<HTMLInputElement>('#til-bankid-totp', toBankid);
  const toBankidReauthLinks = el<HTMLDivElement>('#til-bankid-ny-innlogging', toBankid);

  const toEmailStart = el<HTMLButtonElement>('#til-epost-start');
  const toEmail = el<HTMLFormElement>('#til-epost');
  const toEmailStatus = el<HTMLParagraphElement>('#til-epost-status');
  const toEmailConfirm = el<HTMLButtonElement>('#til-epost-bekreft');
  const toEmailUnderstood = el<HTMLInputElement>('#til-epost-forstar');

  let pendingLinkProvider: ProviderSummary | null = null;
  let activeCallbackErrorCode: string | null = null;
  let hasLoadedSession = false;

  // En kobling som feilet, kommer tilbake hit med en fast kode, aldri
  // leverandørens egen tekst. Et bytte til BankID som gikk gjennom, kommer
  // tilbake med ?byttet=bankid, og beskjeden vises bare når økten bekrefter det.
  const pageParams = new URLSearchParams(window.location.search);
  const linkError = pageParams.get('error');
  if (linkError !== null) {
    activeCallbackErrorCode = linkError;
    setStatus(waysStatus, callbackErrorMessage(linkError) ?? 'Koblingen feilet. Prøv en gang til.');
  }
  const switched = pageParams.get('byttet');

  function forgetQuery(): void {
    try {
      window.history.replaceState(null, '', window.location.pathname + window.location.hash);
    } catch {
      // Beskjeden er allerede vist; resten av siden virker uansett.
    }
  }

  function clearWaysStatus(): void {
    activeCallbackErrorCode = null;
    clearStatus(waysStatus);
    waysReauthLinks?.replaceChildren();
  }

  function wayRow(title: string, detail: string, action: HTMLElement | null): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const name = document.createElement('span');
    name.className = 'enhet';
    name.textContent = title;
    const more = document.createElement('span');
    more.className = 'tider';
    more.textContent = detail;
    text.append(name, more);
    item.append(text);
    if (action !== null) item.append(action);
    return item;
  }

  function identityRow(identity: AccountIdentity): HTMLLIElement {
    const used =
      identity.last_login_at === null
        ? 'ikke brukt ennå'
        : `sist brukt ${deps.timeFormatter.format(new Date(identity.last_login_at))}`;
    const detail = `Koblet til ${deps.dateFormatter.format(new Date(identity.linked_at))}, ${used}`;
    // BankID fjernes aldri med en knapp. Veien ut er byttet til e-post, som
    // tar den bort først når lenken i e-posten har satt et passord.
    if (identity.provider === 'bankid') {
      return wayRow(identity.label, `${detail}. Den eneste måten inn på kontoen.`, null);
    }
    if (!identity.removable) {
      return wayRow(
        identity.label,
        `${detail}. Den eneste måten inn, så den kan ikke fjernes.`,
        null,
      );
    }
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost btn-small';
    button.textContent = 'Fjern';
    button.addEventListener('click', () => {
      if (button.disabled) return;
      button.disabled = true;
      clearWaysStatus();
      void unlinkAccountIdentity(identity.provider)
        .then(async () => {
          // Økten må hentes på nytt: «logg inn på nytt med …» under sletting
          // skal ikke tilby en innlogging som nettopp ble fjernet.
          const refreshed = await loadSession(true).catch(() => null);
          if (refreshed !== null) deps.onSessionUpdated(refreshed);
          await refresh().catch(() => undefined);
          setStatus(waysStatus, `Innlogging med ${identity.label} er fjernet.`, 'ok');
        })
        .catch((error: unknown) => {
          setStatus(waysStatus, errorMessage(error, 'Vi fikk ikke fjernet innloggingen.'));
          button.disabled = false;
        });
    });
    return wayRow(identity.label, detail, button);
  }

  function closeLinkDialog(): void {
    pendingLinkProvider = null;
    linkForm.reset();
    clearStatus(linkDialogStatus);
    linkConfirmBtn.disabled = false;
    if (linkDialog.open) linkDialog.close();
  }

  el('#koble-dialog-avbryt').addEventListener('click', closeLinkDialog);
  linkDialog.addEventListener('click', (event) => {
    if (event.target === linkDialog) closeLinkDialog();
  });
  linkDialog.addEventListener('close', () => {
    linkForm.reset();
    clearStatus(linkDialogStatus);
    linkConfirmBtn.disabled = false;
    pendingLinkProvider = null;
  });

  function startVerifiedProviderLink(
    provider: ProviderSummary,
    password: string | null,
    totpCode: string | null,
    triggerButton?: HTMLButtonElement,
  ): void {
    if (triggerButton) triggerButton.disabled = true;
    linkConfirmBtn.disabled = true;
    clearWaysStatus();
    void startProviderLink(provider.code, password, '/konto/#innloggingsmater', totpCode)
      .then(({ authorization_url: url }) => {
        const safeUrl = safeExternalHttpsUrl(url);
        if (safeUrl === null) {
          throw new Error('Ugyldig videresendingslenke fra serveren.');
        }
        closeLinkDialog();
        window.location.assign(safeUrl);
      })
      .catch((error: unknown) => {
        const msg = errorMessage(error, `Vi fikk ikke startet kobling til ${provider.label}.`);
        if (linkDialog.open) {
          setStatus(linkDialogStatus, msg);
          linkConfirmBtn.disabled = false;
        } else {
          setStatus(waysStatus, msg);
          const user = deps.getSession().user;
          if (
            waysReauthLinks !== null &&
            error instanceof ApiError &&
            error.code === 'reauthentication_required' &&
            !user.has_password
          ) {
            renderReauthProviderLinks(waysReauthLinks, user.providers, '/konto/#innloggingsmater');
          }
        }
        if (triggerButton) triggerButton.disabled = false;
      });
  }

  linkForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (pendingLinkProvider === null || linkConfirmBtn.disabled) return;
    clearStatus(linkDialogStatus);
    const user = deps.getSession().user;
    const password = user.has_password ? linkPasswordInput.value : null;
    if (user.has_password && (password === null || password === '')) {
      setStatus(linkDialogStatus, 'Skriv inn passordet ditt for å fortsette.');
      linkPasswordInput.focus();
      return;
    }
    const totpCode = user.totp_enabled ? linkTotpInput.value.trim() : null;
    if (user.totp_enabled && (totpCode === null || totpCode === '')) {
      setStatus(linkDialogStatus, 'Skriv inn engangskoden din for å fortsette.');
      linkTotpInput.focus();
      return;
    }
    startVerifiedProviderLink(pendingLinkProvider, password, totpCode);
  });

  function updateToBankid(): void {
    const user = deps.getSession().user;
    toBankidConfirm.disabled = !canConfirmBankidSwitch({
      hasPassword: user.has_password,
      totpEnabled: Boolean(user.totp_enabled),
      understood: toBankidUnderstood.checked,
      password: toBankidPassword.value,
      totpCode: toBankidTotp.value,
    });
  }

  function syncProof(): void {
    if (!hasLoadedSession) return;
    const user = deps.getSession().user;
    show(el('#til-bankid-passord', toBankid), user.has_password);
    show(toBankidTotpField, Boolean(user.totp_enabled));
    if (!user.totp_enabled) toBankidTotp.value = '';
    if (!toBankid.hidden) updateToBankid();
  }

  function openToBankid(): void {
    const user = deps.getSession().user;
    toBankid.reset();
    clearStatus(toBankidStatus);
    toBankidReauthLinks.replaceChildren();
    show(el('#til-bankid-passord', toBankid), user.has_password);
    show(toBankidTotpField, Boolean(user.totp_enabled));
    show(el('#koble-til'), false);
    show(toBankid, true);
    updateToBankid();
    if (user.has_password) toBankidPassword.focus();
    else if (user.totp_enabled) toBankidTotp.focus();
  }

  function closeToBankid(): void {
    toBankid.reset();
    clearStatus(toBankidStatus);
    toBankidReauthLinks.replaceChildren();
    show(toBankid, false);
    show(el('#koble-til'), true);
  }

  toBankidUnderstood.addEventListener('change', updateToBankid);
  toBankidPassword.addEventListener('input', updateToBankid);
  toBankidTotp.addEventListener('input', updateToBankid);
  el('#til-bankid-avbryt').addEventListener('click', closeToBankid);

  toBankid.addEventListener('submit', (event) => {
    event.preventDefault();
    if (toBankidConfirm.disabled) return;
    const user = deps.getSession().user;
    const password = user.has_password ? toBankidPassword.value : null;
    const totpCode = user.totp_enabled ? toBankidTotp.value.trim() : null;
    toBankidConfirm.disabled = true;
    clearStatus(toBankidStatus);
    toBankidReauthLinks.replaceChildren();
    void startBankidLink(password, '/konto/?byttet=bankid#innloggingsmater', totpCode)
      .then(({ authorization_url: url }) => {
        const safeUrl = safeExternalHttpsUrl(url);
        if (safeUrl === null) {
          throw new Error('Ugyldig videresendingslenke fra serveren.');
        }
        toBankid.reset();
        window.location.assign(safeUrl);
      })
      .catch((error: unknown) => {
        setStatus(toBankidStatus, errorMessage(error, 'Vi fikk ikke startet byttet til BankID.'));
        // En konto uten passord må ha logget inn nylig. Tilby det samme som
        // under sletting: logg inn på nytt, og kom tilbake hit.
        if (
          error instanceof ApiError &&
          error.code === 'reauthentication_required' &&
          !user.has_password
        ) {
          renderReauthProviderLinks(
            toBankidReauthLinks,
            user.providers,
            '/konto/#innloggingsmater',
          );
        }
        updateToBankid();
      });
  });

  toEmailStart.addEventListener('click', () => {
    toEmail.reset();
    clearStatus(toEmailStatus);
    el('#til-epost-adresse').textContent = deps.getSession().user.email;
    toEmailConfirm.disabled = true;
    show(toEmailStart, false);
    show(toEmail, true);
  });

  toEmailUnderstood.addEventListener('change', () => {
    toEmailConfirm.disabled = !toEmailUnderstood.checked;
  });

  el('#til-epost-avbryt').addEventListener('click', () => {
    toEmail.reset();
    clearStatus(toEmailStatus);
    show(toEmail, false);
    show(toEmailStart, true);
  });

  toEmail.addEventListener('submit', (event) => {
    event.preventDefault();
    if (toEmailConfirm.disabled) return;
    toEmailConfirm.disabled = true;
    clearStatus(toEmailStatus);
    void requestSwitchToEmail()
      .then(({ sent, email }) => {
        if (!sent) {
          setStatus(toEmailStatus, 'Vi fikk ikke sendt e-posten. Prøv igjen om litt.');
          toEmailConfirm.disabled = false;
          return;
        }
        toEmail.reset();
        show(toEmail, false);
        show(toEmailStart, true);
        activeCallbackErrorCode = null;
        setStatus(
          waysStatus,
          `Lenken er sendt til ${email}. Den virker i en halvtime. Til du har valgt passord med ` +
            'den, logger du inn med BankID som før.',
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(toEmailStatus, errorMessage(error, 'Vi fikk ikke sendt lenken.'));
        toEmailConfirm.disabled = false;
      });
  });

  /** «Koble til …». Alle leverandører bruker POST etter bekreftet identitet (SEC-06). */
  function connectButton(provider: ProviderSummary): HTMLElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost btn-small';
    button.textContent = `Koble til ${provider.label}`;
    if (provider.code === 'bankid') {
      button.addEventListener('click', openToBankid);
      return button;
    }
    button.addEventListener('click', () => {
      if (button.disabled) return;
      clearWaysStatus();
      const user = deps.getSession().user;
      if (!user.has_password && !user.totp_enabled) {
        startVerifiedProviderLink(provider, null, null, button);
        return;
      }
      pendingLinkProvider = provider;
      linkForm.reset();
      clearStatus(linkDialogStatus);
      linkDialogTitle.textContent = `Koble til ${provider.label}`;
      linkDialogText.textContent =
        `Bekreft identiteten din for å koble ${provider.label} til Myntos-kontoen.`;
      show(linkPasswordField, Boolean(user.has_password));
      show(linkTotpField, Boolean(user.totp_enabled));
      linkConfirmBtn.disabled = false;
      if (!linkDialog.open) linkDialog.showModal();
      if (user.has_password) linkPasswordInput.focus();
      else if (user.totp_enabled) linkTotpInput.focus();
    });
    return button;
  }

  async function refresh(): Promise<void> {
    try {
      const [identities, offered] = await Promise.all([
        listAccountIdentities(),
        getProviders().catch(() => null),
      ]);
      const user = deps.getSession().user;
      hasLoadedSession = true;
      const bankid = isBankidAccount(user);
      el('#metode').textContent = describeSignIn(user);
      show(el('#mater-hint'), !bankid);
      el('#innlogginger-hint').textContent = bankid
        ? 'Her er du logget inn nå. Kjenner du ikke igjen en av dem, logg den ut.'
        : 'Her er du logget inn nå. Kjenner du ikke igjen en av dem, logg den ut og bytt passord.';

      // En BankID-konto har ikke passord og kan ikke få et uten å bytte, så
      // en rad som sa «Ikke satt» ville se ut som noe man kunne gjøre noe med.
      const password = wayRow('Passord', user.has_password ? 'Satt' : 'Ikke satt', null);
      el('#mater').replaceChildren(...(bankid ? [] : [password]), ...identities.map(identityRow));

      // Bare det denne installasjonen faktisk har satt opp, og bare det som
      // ikke er koblet til fra før. Ingenting kobles til en BankID-konto.
      const linked = new Set(identities.map((identity) => identity.provider));
      el('#koble-til').replaceChildren(
        ...(bankid ? [] : (offered?.providers ?? []))
          .filter((provider) => !linked.has(provider.code))
          .map(connectButton),
      );

      const mailed = offered?.email_delivery ?? false;
      deps.onEmailDeliveryResolved(mailed);
      const emailReleased = Boolean(user.email_released);
      if (bankid) show(toBankid, false);
      else show(toEmail, false);
      if (emailReleased) show(toEmail, false);
      show(toEmailStart, bankid && mailed && !emailReleased && toEmail.hidden);
      show(el('#til-epost-mangler-adresse'), bankid && mailed && emailReleased);
      show(el('#til-epost-umulig'), bankid && offered !== null && !mailed);
    } catch (error: unknown) {
      setStatus(waysStatus, errorMessage(error, 'Vi fikk ikke hentet innloggingsmåtene dine.'));
    }
  }

  function applyReturnStatus(session: Session): void {
    hasLoadedSession = true;
    if (switched !== null || linkError !== null) forgetQuery();
    if (switched === 'bankid' && isBankidAccount(session.user)) {
      activeCallbackErrorCode = null;
      setStatus(
        waysStatus,
        'Du logger nå inn med BankID, og bare med BankID. Passordet og innlogging med Google ' +
          'eller Microsoft er fjernet, og du er logget ut på alle andre enheter.',
        'ok',
      );
    }
  }

  function syncLanguage(): void {
    if (hasLoadedSession) {
      el('#metode').textContent = describeSignIn(deps.getSession().user);
    }
    if (activeCallbackErrorCode !== null) {
      setStatus(
        waysStatus,
        callbackErrorMessage(activeCallbackErrorCode) ?? 'Koblingen feilet. Prøv en gang til.',
      );
    }
  }

  window.addEventListener('pagehide', () => {
    closeLinkDialog();
    toBankid.reset();
    if (hasLoadedSession) updateToBankid();
  });

  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return;
    for (const btn of el('#koble-til').querySelectorAll<HTMLButtonElement>('button')) {
      btn.disabled = false;
    }
  });

  return { refresh, syncProof, syncLanguage, applyReturnStatus };
}
