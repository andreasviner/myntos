/**
 * Unconfirmed / released email address card (`#epost-kort`) and header email
 * renderer extracted from `/konto/`.
 */

import { ApiError, sendVerificationMail, updateAccountEmail, type Session } from '../api';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { loadSession } from '../session';
import { isBankidAccount } from '../signin';

export interface KontoEmailSectionDeps {
  getSession: () => Session | null;
  onSessionUpdated: (next: Session) => void;
  onAfterEmailSaved: () => Promise<void>;
}

export interface KontoEmailSectionController {
  renderHeaderEmail(): void;
  renderEmailSection(): void;
  setEmailDeliveryAvailable(available: boolean): void;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function mountKontoEmailSection(
  deps: KontoEmailSectionDeps,
): KontoEmailSectionController {
  const headerEmail = el<HTMLParagraphElement>('#epost');
  const emailCard = el<HTMLElement>('#epost-kort');
  const emailStatus = el<HTMLParagraphElement>('#epost-status');
  const emailReleasedWarn = el<HTMLParagraphElement>('#epost-frigjort-varsel');
  const emailUnverifiedBankid = el<HTMLParagraphElement>('#epost-ubekreftet-bankid');
  const emailUnverifiedRegular = el<HTMLParagraphElement>('#epost-ubekreftet-vanlig');
  const emailSendRow = el<HTMLDivElement>('#epost-send-rad');
  const emailResendBtn = el<HTMLButtonElement>('#epost-send-ny');
  const emailForm = el<HTMLFormElement>('#epost-form');
  const emailInput = el<HTMLInputElement>('#epost-input');
  const emailInputHint = el<HTMLSpanElement>('#epost-input-hint');
  const emailSaveBtn = el<HTMLButtonElement>('#epost-lagre');

  let emailDeliveryAvailable = false;
  let emailInputTouched = false;

  function renderHeaderEmail(): void {
    const session = deps.getSession();
    if (session === null) return;
    if (session.user.email_released) {
      headerEmail.removeAttribute('data-no-translate');
      headerEmail.textContent = t('Ingen bekreftet e-postadresse', 'No confirmed email address');
    } else {
      headerEmail.setAttribute('data-no-translate', '');
      headerEmail.textContent = session.user.email;
    }
  }

  function renderEmailSection(): void {
    const session = deps.getSession();
    if (session === null) return;
    const bankid = isBankidAccount(session.user);
    const verified = session.user.email_verified;
    const released = Boolean(session.user.email_released);
    const showCard = !verified && (bankid || emailDeliveryAvailable);
    show(emailCard, showCard);
    if (!showCard) return;

    show(emailReleasedWarn, released);
    show(emailUnverifiedBankid, bankid && !released);
    show(emailUnverifiedRegular, !bankid && !released);
    if (!released) {
      el('#epost-kort-adresse-bankid').textContent = session.user.email;
      el('#epost-kort-adresse-vanlig').textContent = session.user.email;
    }
    show(emailSendRow, !released && emailDeliveryAvailable);
    show(emailForm, bankid && !verified);
    show(emailInputHint, emailDeliveryAvailable);
    if (bankid && !verified && !emailInputTouched) {
      emailInput.value = released ? '' : session.user.email;
    }
  }

  emailInput.addEventListener('input', () => {
    emailInputTouched = true;
  });

  emailResendBtn.addEventListener('click', () => {
    const session = deps.getSession();
    if (session === null || session.user.email_released || emailResendBtn.disabled) return;
    emailResendBtn.disabled = true;
    clearStatus(emailStatus);
    void sendVerificationMail()
      .then(({ sent }) => {
        setStatus(
          emailStatus,
          sent
            ? t(
                'Ny bekreftelseslenke er sendt. Den forrige lenken virker ikke lenger.',
                'A new confirmation link has been sent. The previous link no longer works.',
              )
            : t(
                'Vi fikk ikke sendt e-posten. Prøv igjen om litt.',
                'We could not send the email. Please try again shortly.',
              ),
          sent ? 'ok' : 'error',
        );
        emailResendBtn.disabled = sent;
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.code === 'email_already_verified') {
          void loadSession(true)
            .then((refreshed) => {
              if (refreshed !== null) deps.onSessionUpdated(refreshed);
              renderHeaderEmail();
              renderEmailSection();
            })
            .catch(() => undefined);
          return;
        }
        setStatus(
          emailStatus,
          errorMessage(error, t('Vi fikk ikke sendt e-posten.', 'We could not send the email.')),
        );
        emailResendBtn.disabled = false;
      });
  });

  emailForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const session = deps.getSession();
    if (session === null || emailSaveBtn.disabled) return;
    const nextEmail = emailInput.value.trim();
    if (nextEmail === '') {
      setStatus(emailStatus, t('Skriv inn en e-postadresse.', 'Enter an email address.'));
      emailInput.focus();
      return;
    }
    emailSaveBtn.disabled = true;
    clearStatus(emailStatus);
    void updateAccountEmail(nextEmail)
      .then(async (updatedUser) => {
        const refreshed = await loadSession(true).catch(() => null);
        const nextSession: Session =
          refreshed !== null
            ? { ...refreshed, user: { ...refreshed.user, ...updatedUser } }
            : { ...session, user: updatedUser };
        deps.onSessionUpdated(nextSession);
        emailInputTouched = false;
        emailResendBtn.disabled = false;
        renderHeaderEmail();
        renderEmailSection();
        await deps.onAfterEmailSaved().catch(() => undefined);
        setStatus(
          emailStatus,
          emailDeliveryAvailable
            ? t(
                `E-postadressen er lagret. Vi har sendt en bekreftelseslenke til ${updatedUser.email}.`,
                `Email address saved. We have sent a confirmation link to ${updatedUser.email}.`,
              )
            : t('E-postadressen er lagret.', 'Email address saved.'),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          emailStatus,
          errorMessage(
            error,
            t('Vi fikk ikke lagret e-postadressen.', 'We could not save the email address.'),
          ),
        );
      })
      .finally(() => {
        emailSaveBtn.disabled = false;
      });
  });

  return {
    renderHeaderEmail,
    renderEmailSection,
    setEmailDeliveryAvailable(available: boolean): void {
      emailDeliveryAvailable = available;
      renderEmailSection();
    },
  };
}
