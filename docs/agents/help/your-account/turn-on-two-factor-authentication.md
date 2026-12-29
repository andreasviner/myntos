---
title: Turn on or manage two-factor authentication (2FA)
description: How a person turns on TOTP two-factor authentication (tofaktorautentisering) with an authenticator app on Din konto, saves the eight one-time recovery codes, regenerates recovery codes, or turns 2FA off. Use when someone asks how to enable 2FA, lost their recovery codes, or wants to disable 2FA in Myntos.
pages: /konto/ /logg-inn/
---

# Turn on or manage two-factor authentication (2FA)

Verified e-mail and password accounts in Myntos are protected by default with
a 6-digit one-time code sent by e-mail on sign-in (valid for 10 minutes).
Signing in with Google, Microsoft, Apple, or a passkey does not require an
e-mail code. For stronger app-based 2FA (and for companies that require
app/passkey 2FA), password accounts can turn on a 6-digit authenticator app
(such as Google Authenticator, 1Password, Bitwarden or Apple Passord) under
«Din konto». Turning it on replaces the e-mail code with the authenticator app
and generates **eight one-time recovery codes** that are shown once, in case
the person loses their phone. Accounts that sign in with **BankID** sign in
with BankID alone and do not use this TOTP setup; accounts without a password
(Google, Microsoft or Apple only) use two-factor authentication at their
provider.

## They might ask

- «Hvordan slår jeg på tofaktorautentisering i Myntos?»
- «Hvordan aktiverer jeg 2FA?»
- «Hvor finner jeg gjenopprettingskodene mine?»
- «Hvordan slår jeg av tofaktorautentisering?»
- "How do I enable two-factor authentication (2FA) in Myntos?"

## Before they start

- The account must have a **password**. If they only have Google or Microsoft
  sign-in, they either use 2FA with that provider or set a password first:
  [Change or set your password](https://myntos.no/llms/help/your-account/change-or-set-your-password.md).
- They need their current password to start setup, and both their current
  password and a valid 6-digit app code or recovery code to make new recovery
  codes or turn 2FA off.
- They need an authenticator app on their phone or password manager.
- **BankID accounts** cannot turn on TOTP here: BankID is already the account's
  sole, two-factor sign-in method.

## Steps: turn on 2FA

1. Open the menu at the top right and press «Din konto»
   (`https://myntos.no/konto/`), then scroll to «Tofaktorautentisering (2FA)».
2. Press «Sett opp tofaktorautentisering».
3. Type their password in «Passordet ditt» and press «Fortsett». («Avbryt»
   cancels without changing anything.)
4. Scan the QR code with their authenticator app, or copy the manual Base32 key
   with «Kopier nøkkel» and add it manually. The QR code is generated locally in
   the browser and never sent to any external service.
5. Type the 6-digit code shown in the authenticator app into «Engangskode fra
   appen» and press «Bekreft og slå på».
6. **Save the eight recovery codes immediately.** They are shown only once.
   Press «Kopier kodene» or «Last ned som tekstfil» (saves
   `myntos-gjenopprettingskoder.txt`), store them safely outside the phone, and
   then press «Jeg har lagret kodene».

## Steps: make new recovery codes

1. On «Din konto» under «Tofaktorautentisering (2FA)», press «Lag nye
   gjenopprettingskoder».
2. Read the warning («De gamle gjenopprettingskodene slutter å virke så snart du
   lager nye.»), type their password in «Passordet ditt» and a valid code in
   «Engangskode fra appen eller gjenopprettingskode», and press «Lag nye
   koder». Other devices are signed out automatically.
3. Save the eight new codes with «Kopier kodene» or «Last ned som tekstfil»,
   then press «Jeg har lagret kodene».

## Steps: turn off 2FA

1. On «Din konto» under «Tofaktorautentisering (2FA)», press «Slå av
   tofaktorautentisering».
2. Type their password in «Passordet ditt» and a valid code in «Engangskode
   fra appen eller gjenopprettingskode».
3. Tick «Jeg forstår at kontoen bare vil være beskyttet med passord etterpå.»
4. Press «Slå av 2FA». The TOTP secret and all recovery codes are deleted, and
   other devices are signed out automatically.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kontoen logger inn med BankID, som allerede krever tofaktorinnlogging. …» | A BankID account signs in with BankID alone. | Nothing to set up here; BankID is already two-factor. |
| «Tofaktorautentisering i Myntos gjelder kontoer med passord. …» | The account signs in only with Google or Microsoft and has no password. | Enable 2FA on their Google or Microsoft account, or set a Myntos password first. |
| «Tofaktorautentisering er ikke slått på i denne installasjonen.» | This deployment has not configured `TOTP_ENCRYPTION_KEY`. | Contact whoever operates the deployment. |
| «feil passord» | The password typed in «Passordet ditt» is wrong. Counts towards the login lockout. | Type the password again, or reset it if forgotten. |
| «koden stemmer ikke. Sjekk at klokken på enheten er riktig og prøv igjen.» | The 6-digit code did not match the secret. Often caused by an out-of-sync phone clock or typing a code from another account. | Set the phone's time to automatic, wait for the next 30-second code, and try again. |
| «kontoen er midlertidig låst etter for mange forsøk» | Too many wrong passwords or codes in a row. | Wait 15 minutes and try again. |

## Good to know

- **Signing in with 2FA.** On «Logg inn» (`https://myntos.no/logg-inn/`), after
  entering e-mail and password, Myntos asks for «Engangskode eller
  gjenopprettingskode» and «Bekreft kode». Each 6-digit code works only once
  within its 30-second window (replay protection), and each recovery code works
  only once.
- **Resetting a forgotten password does NOT turn off 2FA.** Even after choosing
  a new password from a reset link, signing in still asks for a 6-digit code or
  a recovery code, so a compromised e-mail inbox cannot bypass 2FA.
- **Switching to BankID removes 2FA.** If they later switch the account to
  BankID, the password, TOTP secret and recovery codes are all deleted together.
- **Deleting the account removes 2FA.** Account erasure deletes the TOTP secret,
  recovery codes and any pending login challenges.
- Never share the QR code, manual secret, 6-digit codes or recovery codes with
  anyone, including an AI assistant.

## Related

- [Sign in to Myntos](https://myntos.no/llms/help/getting-started/sign-in.md)
- [Reset a forgotten password](https://myntos.no/llms/help/getting-started/reset-a-forgotten-password.md)
- [Switch your account to BankID](https://myntos.no/llms/help/your-account/switch-to-bankid.md)
- [Delete your account](https://myntos.no/llms/help/your-account/delete-your-account.md)
