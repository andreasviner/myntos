/**
 * Rendering the federated sign-in buttons.
 *
 * Which providers exist is decided by the backend, not by this file: it lists
 * only the ones whose credentials are configured, so a button here always
 * leads somewhere. Adding a provider is therefore a backend change and, if its
 * owner offers one for this use, a brand mark in `ProviderButtons.astro`, and
 * nothing else. BankID has no mark on purpose; see that file.
 */

import { getProviders, providerStartUrl, type ProviderIntent } from './api';
import { maybe, setStatus } from './dom';
import { isEnglish, LANG_EVENT, t } from './i18n';

/** Messages for the markers a failed callback redirects back with. */
export const CALLBACK_ERRORS: Record<string, string> = {
  innlogging_avbrutt: 'Innloggingen ble avbrutt.',
  // Not the same thing as a cancelled login, and the difference matters: this
  // one is our setup, not anything the person did, so it must not tell them to
  // try again. The detail ID-porten sent is in the server log.
  innlogging_ikke_mulig:
    'Innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg. ' +
    'Vi har fått beskjed.',
  for_lav_sikkerhet:
    'Innloggingen ga ikke høyt nok sikkerhetsnivå. Logg inn med BankID, ' +
    'Buypass eller Commfides i stedet for MinID.',
  innlogging_utlopt: 'Innloggingen tok for lang tid. Prøv en gang til.',
  // The callback came back to a browser that did not start the login. Somebody
  // can start a login, stop short of the last step and send that link to
  // another person; finished there, it would sign them into the first account.
  innlogging_annen_nettleser:
    'Innloggingen ble startet i en annen nettleser, eller du har startet en ny innlogging ' +
    'siden. Prøv en gang til herfra.',
  innlogging_feilet: 'Vi fikk ikke bekreftet kontoen din hos leverandøren. Prøv en gang til.',
  unverified_provider_email:
    'Det finnes allerede en Myntos-konto med denne e-postadressen, og leverandøren ' +
    'har ikke bekreftet at adressen er din. Logg inn på vanlig måte i stedet.',
  account_disabled: 'Kontoen er deaktivert.',
  // BankID is the only provider that can produce these two today: it has no
  // address to find an account by, so a login with one that is linked to
  // nothing is refused rather than turned into an account.
  no_linked_account:
    'Ingen Myntos-konto er koblet til denne BankID-en ennå. Har du konto, logg inn som ' +
    'vanlig og bytt til BankID under «Din konto». Ellers kan du opprette en konto med BankID.',
  identity_already_linked:
    'Denne innloggingen er allerede koblet til en annen Myntos-konto, eller kontoen har ' +
    'en av samme slag fra før.',
  // The link was started on one account and finished in a browser signed in
  // as another (or as nobody). Refused, because finishing it would let one
  // person's BankID open somebody else's books.
  kobling_annen_konto:
    'Koblingen ble startet fra en annen innlogging enn den du har nå. Start den på nytt ' +
    'fra «Din konto».',
  // The same refusal for ID-porten: a login started on one account and
  // finished in a browser signed in as another (or as nobody) is not stored,
  // because it would hand one person's filing rights to somebody else.
  innlogging_annen_konto:
    'ID-porten-innloggingen ble startet fra en annen Myntos-innlogging enn den du har nå, ' +
    'så vi tok den ikke i bruk. Start den på nytt herfra.',
  // An account that signs in with BankID signs in with nothing else, because
  // BankID's terms forbid using it to set up or restore a sign-in of our own.
  // The first is the general refusal, on /konto/ for a Google link; the second
  // is a Google or Microsoft login whose verified address is a BankID account's,
  // read on /logg-inn/ and /registrer/, where the BankID button is.
  bankid_account:
    'Kontoen logger inn med BankID, og bare med BankID. Passord, Google og Microsoft kan ' +
    'ikke brukes på den.',
  email_belongs_to_bankid_account:
    'Kontoen med denne e-postadressen logger inn med BankID. Logg inn med BankID i stedet.',
  // Only a crafted link produces this: the switch to BankID starts from the
  // button on /konto/, which asks for the password first.
  bytte_ikke_bekreftet:
    'Bytte til BankID må startes fra «Din konto», der du bekrefter det med passordet ditt.',
  email_already_registered:
    'Det finnes allerede en Myntos-konto med denne e-postadressen. Prøv å logge inn på nytt.',
};

export const CALLBACK_ERRORS_EN: Record<string, string> = {
  innlogging_avbrutt: 'Sign-in was cancelled.',
  innlogging_ikke_mulig:
    'Sign-in could not be started. This is a problem on our end, not yours. We have been notified.',
  for_lav_sikkerhet:
    'The sign-in did not reach a high enough security level. Sign in with BankID, Buypass, or Commfides instead of MinID.',
  innlogging_utlopt: 'Sign-in took too long. Please try again.',
  innlogging_annen_nettleser:
    'Sign-in was started in another browser, or you started a newer sign-in since. Please try again from here.',
  innlogging_feilet: 'We could not verify your account with the provider. Please try again.',
  unverified_provider_email:
    'A Myntos account already exists with this email address, and the provider has not verified that the address is yours. Sign in with your usual method instead.',
  account_disabled: 'This account is disabled.',
  no_linked_account:
    'No Myntos account is linked to this BankID yet. If you already have an account, sign in normally and switch to BankID under "Your account". Otherwise, create a new account with BankID.',
  identity_already_linked:
    'This sign-in is already linked to another Myntos account, or your account already has one of the same kind.',
  kobling_annen_konto:
    'Linking was started from a different session than the one you are currently signed in to. Start again from "Your account".',
  innlogging_annen_konto:
    'The ID-porten sign-in was started from a different Myntos session than your current one, so we did not use it. Please start again from here.',
  bankid_account:
    'This account signs in with BankID, and only with BankID. Password, Google, and Microsoft cannot be used with it.',
  email_belongs_to_bankid_account:
    'The account with this email address signs in with BankID. Sign in with BankID instead.',
  bytte_ikke_bekreftet:
    'Switching to BankID must be started from "Your account", where you confirm with your password.',
  email_already_registered:
    'A Myntos account already exists with this email address. Please try signing in again.',
};

function ownLookup(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

export function callbackErrorMessage(code: string): string | undefined {
  return isEnglish()
    ? (ownLookup(CALLBACK_ERRORS_EN, code) ?? ownLookup(CALLBACK_ERRORS, code))
    : ownLookup(CALLBACK_ERRORS, code);
}

function markFor(code: string): SVGElement | null {
  const template = maybe<HTMLTemplateElement>(`template[data-mark="${CSS.escape(code)}"]`);
  const mark = template?.content.firstElementChild?.cloneNode(true);
  return mark instanceof SVGElement ? mark : null;
}

/**
 * Fetch the configured providers and draw a button for each.
 *
 * A failure to reach the API is reported rather than swallowed: silently
 * rendering nothing looks exactly like the feature never having been built,
 * which is the one outcome that would go unnoticed.
 *
 * `intent` is what the page is for: the sign-up page passes `signup`, so a
 * BankID nobody has linked goes on to ask for an address instead of being
 * refused as an unknown login.
 *
 * `hints` puts a line under one provider's button, by code. The sign-up page
 * uses it to say, next to BankID, that an account made with it signs in only
 * with BankID: a consequence somebody should read before pressing, not after.
 */
export function formatProviderLabel(rawTemplate: string, providerLabel: string): string {
  const template = isEnglish()
    ? rawTemplate === 'Logg inn med %s'
      ? 'Sign in with %s'
      : rawTemplate === 'Registrer med %s'
        ? 'Sign up with %s'
        : rawTemplate === 'Fortsett med %s'
          ? 'Continue with %s'
          : rawTemplate
    : rawTemplate;
  return template.replace('%s', providerLabel);
}

export async function renderProviderButtons(
  redirectTo: string,
  intent: ProviderIntent = 'login',
  hints: Record<string, string> = {},
): Promise<void> {
  const block = maybe<HTMLElement>('[data-provider-block]');
  const list = maybe<HTMLElement>('[data-provider-buttons]');
  const status = maybe<HTMLElement>('[data-provider-status]');
  if (block === null || list === null) return;

  const rawTemplate = block.dataset.labelTemplate ?? 'Fortsett med %s';
  const compactMobile = block.dataset.compactMobile === 'true';

  let providers;
  try {
    providers = (await getProviders()).providers;
  } catch {
    if (status !== null) {
      setStatus(
        status,
        t(
          'Vi fikk ikke hentet innloggingsmetodene. Passord virker fortsatt.',
          'Could not load sign-in methods. Password sign-in still works.',
        ),
      );
    }
    return;
  }
  if (providers.length === 0) return;

  const syncLabels: Array<{ target: Text | HTMLElement; label: string }> = [];
  list.replaceChildren();
  let compactCount = 0;
  for (const provider of providers) {
    const link = document.createElement('a');
    const mark = markFor(provider.code);
    const useCompact = compactMobile && mark !== null;
    if (useCompact) compactCount += 1;
    link.className = `btn btn-ghost btn-block provider-btn${
      compactMobile ? (useCompact ? ' provider-btn-compact' : ' provider-btn-full') : ''
    }`;
    link.href = providerStartUrl(provider.code, redirectTo, intent);
    if (mark !== null) link.append(mark);
    // textContent, never innerHTML: the label comes from the API.
    const fullText = formatProviderLabel(rawTemplate, provider.label);
    if (useCompact) {
      const fullSpan = document.createElement('span');
      fullSpan.className = 'provider-label-full';
      fullSpan.setAttribute('data-no-translate', '');
      fullSpan.textContent = fullText;
      syncLabels.push({ target: fullSpan, label: provider.label });
      const shortSpan = document.createElement('span');
      shortSpan.className = 'provider-label-short';
      shortSpan.setAttribute('aria-hidden', 'true');
      shortSpan.setAttribute('data-no-translate', '');
      shortSpan.textContent = provider.label;
      link.append(fullSpan, shortSpan);
    } else {
      const labelSpan = document.createElement('span');
      labelSpan.setAttribute('data-no-translate', '');
      labelSpan.textContent = fullText;
      syncLabels.push({ target: labelSpan, label: provider.label });
      link.append(labelSpan);
    }
    list.append(link);
    const hint = ownLookup(hints, provider.code);
    if (hint !== undefined) {
      const line = document.createElement('p');
      line.className = 'provider-hint';
      line.textContent = hint;
      list.append(line);
    }
  }
  if (compactMobile) {
    list.dataset.compactCount = String(compactCount);
  } else {
    delete list.dataset.compactCount;
  }
  document.addEventListener(LANG_EVENT, () => {
    for (const item of syncLabels) {
      item.target.textContent = formatProviderLabel(rawTemplate, item.label);
    }
  });
  block.hidden = false;
}
