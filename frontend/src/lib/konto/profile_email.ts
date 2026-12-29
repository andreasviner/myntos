/**
 * Self-service «Endre navn» and «Endre e-postadresse» controller for `/konto/`.
 */

import { ApiError, requestEmailChange, updateAccountProfile, type User } from '../api';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { t } from '../i18n';
import { loadSession } from '../session';
import { isBankidAccount } from '../signin';
import { renderReauthProviderLinks } from './signin_methods';

export interface KontoProfileEmailDeps {
  getUser: () => User | null;
  onUserUpdated: (updated: User) => void;
}

export interface KontoProfileEmailController {
  syncFromUser(user: User): void;
}

export function mountKontoProfileEmail(
  deps: KontoProfileEmailDeps,
): KontoProfileEmailController {
  const nameForm = el<HTMLFormElement>('#profil-navn-form');
  const nameInput = el<HTMLInputElement>('#profil-navn-input');
  const nameSubmit = el<HTMLButtonElement>('#profil-navn-submit');
  const nameStatus = el<HTMLParagraphElement>('#profil-navn-status');

  const emailChangeCard = el<HTMLElement>('#epost-bytte-kort');
  const emailHintVerified = el<HTMLParagraphElement>('#epost-bytte-hint-bekreftet');
  const emailHintUnverified = el<HTMLParagraphElement>('#epost-bytte-hint-ubekreftet');
  const emailCurrent = el<HTMLElement>('#epost-bytte-na');
  const emailForm = el<HTMLFormElement>('#epost-bytte-form');
  const emailNewInput = el<HTMLInputElement>('#epost-bytte-ny');
  const emailPassField = el<HTMLLabelElement>('#epost-bytte-passord-felt');
  const emailPassInput = el<HTMLInputElement>('#epost-bytte-passord');
  const emailOauthHint = el<HTMLParagraphElement>('#epost-bytte-oauth-hint');
  const emailTotpField = el<HTMLLabelElement>('#epost-bytte-totp-felt');
  const emailTotpInput = el<HTMLInputElement>('#epost-bytte-totp');
  const emailReauthLinks = maybe<HTMLDivElement>('#epost-bytte-ny-innlogging', emailForm);
  const emailSubmit = el<HTMLButtonElement>('#epost-bytte-submit');
  const emailStatus = el<HTMLParagraphElement>('#epost-bytte-status');
  let scrolledToEmailChange = false;

  function syncFromUser(user: User): void {
    if (document.activeElement !== nameInput) {
      nameInput.value = user.full_name;
    }
    // Allow unverified password/federated accounts to fix signup typos via the
    // verified two-step flow; unverified BankID accounts use #epost-kort instead.
    const showEmailChange =
      user.email_released !== true && (user.email_verified || !isBankidAccount(user));
    show(emailChangeCard, showEmailChange);
    show(emailHintVerified, user.email_verified);
    show(emailHintUnverified, !user.email_verified);
    emailCurrent.textContent = user.email;
    show(emailPassField, user.has_password);
    emailPassInput.required = user.has_password;
    show(emailOauthHint, !user.has_password);
    show(emailTotpField, user.totp_enabled === true);
    if (user.totp_enabled !== true) emailTotpInput.value = '';

    if (
      showEmailChange &&
      !scrolledToEmailChange &&
      window.location.hash.toLowerCase() === '#epost-bytte-kort'
    ) {
      scrolledToEmailChange = true;
      emailChangeCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
      emailNewInput.focus();
    }
  }

  nameForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (nameSubmit.disabled) return;
    const trimmed = nameInput.value.trim();
    if (trimmed.length < 2) {
      setStatus(
        nameStatus,
        t('Skriv inn et navn på minst 2 tegn.', 'Enter a name with at least 2 characters.'),
      );
      nameInput.focus();
      return;
    }
    clearStatus(nameStatus);
    nameSubmit.disabled = true;
    nameSubmit.textContent = t('Lagrer …', 'Saving …');

    void updateAccountProfile(trimmed)
      .then((updated) => {
        deps.onUserUpdated(updated);
        for (const node of document.querySelectorAll<HTMLElement>('[data-session-name]')) {
          node.textContent = updated.full_name;
        }
        nameInput.value = updated.full_name;
        void loadSession(true);
        setStatus(
          nameStatus,
          t('Navnet ditt er oppdatert.', 'Your name has been updated.'),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          nameStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke oppdatert navnet ditt.', 'Could not update your name.'),
        );
      })
      .finally(() => {
        nameSubmit.disabled = false;
        nameSubmit.textContent = t('Endre navn', 'Change name');
      });
  });

  emailForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (emailSubmit.disabled) return;
    const user = deps.getUser();
    if (user === null) return;
    emailReauthLinks?.replaceChildren();
    const newEmail = emailNewInput.value.trim();
    if (!newEmail) {
      setStatus(
        emailStatus,
        t('Skriv inn den nye e-postadressen.', 'Enter the new email address.'),
      );
      emailNewInput.focus();
      return;
    }
    if (user.has_password && emailPassInput.value === '') {
      setStatus(
        emailStatus,
        t(
          'Skriv inn passordet ditt for å endre e-postadressen.',
          'Enter your password to change your email address.',
        ),
      );
      emailPassInput.focus();
      return;
    }
    if (user.totp_enabled === true && emailTotpInput.value.trim() === '') {
      setStatus(
        emailStatus,
        t(
          'Skriv inn engangskoden fra autentiseringsappen.',
          'Enter the one-time code from your authenticator app.',
        ),
      );
      emailTotpInput.focus();
      return;
    }

    clearStatus(emailStatus);
    emailSubmit.disabled = true;
    emailSubmit.textContent = t('Sender lenke …', 'Sending link …');

    const password = user.has_password ? emailPassInput.value || null : null;
    const totpCode = user.totp_enabled === true ? emailTotpInput.value.trim() || null : null;

    void requestEmailChange({
      new_email: newEmail,
      password,
      totp_code: totpCode,
    })
      .then(({ email_sent }) => {
        emailForm.reset();
        if (email_sent) {
          setStatus(
            emailStatus,
            t(
              `Hvis adressen kan brukes, er en bekreftelseslenke sendt til ${newEmail}. Lenken er gyldig i 24 timer.`,
              `If the address is available, a confirmation link has been sent to ${newEmail}. The link is valid for 24 hours.`,
            ),
            'ok',
          );
        } else {
          setStatus(
            emailStatus,
            t(
              'Forespørselen ble registrert, men denne installasjonen sender ikke e-post ennå.',
              'The request was recorded, but outgoing email is not configured on this installation yet.',
            ),
          );
        }
      })
      .catch((error: unknown) => {
        if (
          emailReauthLinks !== null &&
          error instanceof ApiError &&
          error.code === 'reauthentication_required' &&
          !user.has_password
        ) {
          renderReauthProviderLinks(emailReauthLinks, user.providers, '/konto/#epost-bytte-kort');
        }
        setStatus(
          emailStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke startet byttet av e-postadresse.',
                'Could not start the email address change.',
              ),
        );
      })
      .finally(() => {
        emailSubmit.disabled = false;
        emailSubmit.textContent = t('Endre e-postadresse', 'Change email address');
      });
  });

  window.addEventListener('pagehide', () => {
    emailPassInput.value = '';
    emailTotpInput.value = '';
  });

  return { syncFromUser };
}
